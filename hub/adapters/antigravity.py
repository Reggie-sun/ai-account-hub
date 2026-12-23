"""Antigravity Platform Adapter — real multi-account management via official `agy` CLI.

Supports:
- Default personal Antigravity account (`~/.local/bin/agy`)
- Any number of isolated Antigravity / Gemini Team accounts under per-seat HOME directories
  (managed cleanly in `~/.local/share/ai-account-hub/antigravity_profiles.json` and
  `~/.local/share/agy-profiles/`).
- Strictly read-only quota & login status checks (`agy login --status`, `agy usage --json`)
  with zero model token consumption and zero credential file reading.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import threading
import time
from typing import Any

from ..agy_handoff import ensure_seat_hooks
from ..agy_scheduler import (
    AGY_SCHED_HOST,
    AGY_SCHED_PORT,
    DEFAULT_STRATEGY,
    VALID_STRATEGIES,
    _http_json as _sched_http,
    agy_dispatcher_replaced,
)
from ..models import AccountRecord, QuotaWindow, ServiceState, mask_email, sanitize_text
from ..store import HubStore
from ..terminal import enriched_env, launch_in_terminal
from .base import AdapterError, PlatformAdapter

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
PROFILE_RUNNER = PROJECT_ROOT / "scripts/agy-profile.sh"
DESKTOP_APP_RUNNER = PROJECT_ROOT / "scripts/agy-app.sh"
AGY_SCHED_UNIT_FILE = Path.home() / ".config/systemd/user/ai-account-hub-agy-scheduler.service"
AGY_BIN = Path.home() / ".local/bin/agy.real"  # ~/.local/bin/agy is the AI account hub dispatcher
AGY_PROFILES_ROOT = Path.home() / ".local/share/agy-profiles"
CACHE_TTL_SEC = 120.0

_SIGNED_IN_RE = re.compile(r"Signed in as\s+([^\s()]+)", re.IGNORECASE)


def _default_seed_profiles() -> list[dict[str, Any]]:
    return [
        {
            "id": "personal",
            "slot": 1,
            "name": "个人主账号",
            "alias": "personal",
            "email": "",
            "plan": "Google Personal",
            "mode": "default",
            "home_dir": None,
            "builtin": True,
            "enabled": True,
            "in_scheduler": True,
            "default_note": "本机默认 Antigravity 账号（自动检测 agy CLI 登录态）",
        },
    ]


def parse_agy_usage_json(raw_stdout: str) -> dict[str, Any]:
    """Parse `agy usage --json` stdout into normalized QuotaWindow objects."""
    parsed: dict[str, Any] | None = None
    for line in reversed(raw_stdout.splitlines()):
        stripped = line.strip()
        if stripped.startswith("{") and stripped.endswith("}"):
            try:
                candidate = json.loads(stripped)
                if isinstance(candidate, dict) and "command" in candidate:
                    parsed = candidate
                    break
            except json.JSONDecodeError:
                continue
    if not parsed:
        # Fallback: try whole stdout
        try:
            candidate = json.loads(raw_stdout.strip())
            if isinstance(candidate, dict):
                parsed = candidate
        except json.JSONDecodeError:
            parsed = None
    if not parsed:
        return {"ok": False, "five_hour": None, "weekly": None, "scoped": [], "models_desc": None}

    data = ((parsed.get("command") or {}).get("data") or {})
    groups = data.get("groups") or []
    five_hour: QuotaWindow | None = None
    weekly: QuotaWindow | None = None
    scoped: list[QuotaWindow] = []
    models_desc: str | None = None

    for idx, grp in enumerate(groups):
        gname = str(grp.get("name") or "")
        buckets = grp.get("buckets") or []
        is_primary = idx == 0 or "gemini" in gname.lower()
        if is_primary and grp.get("description") and not models_desc:
            models_desc = str(grp["description"])

        for b in buckets:
            frac = b.get("remaining_fraction")
            if frac is None:
                continue
            try:
                rem = round(max(0.0, min(1.0, float(frac))) * 100.0, 1)
            except (TypeError, ValueError):
                continue
            used = round(100.0 - rem, 1)
            win = str(b.get("window") or "").lower()
            reset_at = b.get("reset_time") or None
            if is_primary:
                if win == "5h":
                    five_hour = QuotaWindow(
                        remaining_percent=rem,
                        used_percent=used,
                        resets_at=reset_at,
                        window_minutes=300,
                        known=True,
                        label="5小时",
                    )
                elif win == "weekly":
                    weekly = QuotaWindow(
                        remaining_percent=rem,
                        used_percent=used,
                        resets_at=reset_at,
                        window_minutes=10080,
                        known=True,
                        label="周额度",
                    )
            else:
                short_grp = "Claude / GPT" if "claude" in gname.lower() else gname
                suffix = "5小时" if win == "5h" else "周" if win == "weekly" else win
                scoped.append(
                    QuotaWindow(
                        remaining_percent=rem,
                        used_percent=used,
                        resets_at=reset_at,
                        window_minutes=300 if win == "5h" else 10080 if win == "weekly" else None,
                        known=True,
                        label=f"{short_grp} {suffix}".strip(),
                    )
                )

    return {
        "ok": True,
        "five_hour": five_hour,
        "weekly": weekly,
        "scoped": scoped,
        "models_desc": models_desc,
    }


class AntigravityAdapter(PlatformAdapter):
    """Real multi-account Antigravity adapter backed by official `agy` CLI isolation."""

    platform_id = "antigravity"
    display_name = "Antigravity"
    brand_icon = "/brands/antigravity.png"
    brand_color = "#4F8CFF"
    status = "active"
    version = "1.0.0"
    description = "统一管理本机主账号与多个独立隔离 Antigravity / Gemini 席位，支持只读额度回读与 AGU 并发调度"

    def __init__(self, store: HubStore) -> None:
        self.store = store
        self._registry_path = self.store.data_dir / "antigravity_profiles.json"
        self._lock = threading.Lock()
        self._snap_lock = threading.Lock()
        self._cache: dict[str, dict[str, Any]] = {}

    def capabilities(self) -> dict[str, bool]:
        return {
            "list_accounts": True,
            "add_account": True,
            "reauth": True,
            "edit_note": True,
            "quota_5h": True,
            "quota_weekly": True,
            "credits_balance": False,
            "refresh_quota": True,
            "set_current": True,
            "scheduler_membership": True,
            "pause_resume": True,
            "remove_account": True,
            "strategy_switch": True,
            "service_control": True,
            "runtime_logs": True,
        }

    def _probe_scheduler(self) -> dict[str, Any] | None:
        res = _sched_http("GET", "/api/status", port=AGY_SCHED_PORT, timeout=1.5)
        if res and res[0] == 200 and res[1].get("status") == "ok":
            return res[1]
        return None

    # --- Profile Registry Persistence ---
    def _load_registry(self) -> dict[str, Any]:
        with self._lock:
            if self._registry_path.is_file():
                try:
                    data = json.loads(self._registry_path.read_text(encoding="utf-8"))
                    if isinstance(data, dict) and isinstance(data.get("profiles"), list):
                        return data
                except (OSError, json.JSONDecodeError):
                    pass
            data = {
                "current_id": "personal",
                "strategy": DEFAULT_STRATEGY,
                "profiles": _default_seed_profiles(),
            }
            self._save_registry_locked(data)
            return data

    def _save_registry_locked(self, data: dict[str, Any]) -> None:
        self.store.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = self._registry_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        tmp.replace(self._registry_path)

    def _save_registry(self, data: dict[str, Any]) -> None:
        with self._lock:
            self._save_registry_locked(data)

    def _find_profile(self, data: dict[str, Any], account_id: str) -> dict[str, Any]:
        for prof in data.get("profiles") or []:
            if str(prof.get("id")) == str(account_id):
                return prof
        raise AdapterError(f"未找到 Antigravity 账号：{account_id}")

    # --- CLI Runner (Read-Only Probing) ---
    @staticmethod
    def _run_isolated_cmd(cmd: list[str], *, timeout: int, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
            start_new_session=True,
        )
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                proc.kill()
            proc.wait()
            raise
        return subprocess.CompletedProcess(cmd, proc.returncode, stdout or "", stderr or "")

    def _runner_cmd(self, prof: dict[str, Any], *agy_args: str) -> list[str]:
        mode = "default" if prof.get("mode") == "default" else str(prof.get("home_dir") or "")
        return [str(PROFILE_RUNNER), mode, *agy_args]

    def _launch_desktop_app_for_profile(self, prof: dict[str, Any]) -> None:
        mode = "default" if prof.get("mode") == "default" else str(prof.get("home_dir") or "")
        if not mode:
            raise AdapterError(f"账号 {prof.get('name') or prof.get('id')} 缺少隔离目录，无法启动桌面端。")
        res = subprocess.run(
            [str(DESKTOP_APP_RUNNER), mode],
            capture_output=True,
            text=True,
            env=enriched_env(),
            timeout=10,
            check=False,
        )
        if res.returncode != 0:
            err = (res.stderr or res.stdout or "").strip() or f"exit {res.returncode}"
            raise AdapterError(f"启动 Antigravity 桌面端失败：{sanitize_text(err, 220)}")

    def _login_cmd(self, prof: dict[str, Any]) -> list[str]:
        """Login command; isolated seats pre-fill the expected Google account via login_hint."""
        cmd = self._runner_cmd(prof, "login")
        hint = str(prof.get("email") or "").strip()
        if prof.get("mode") == "isolated" and hint:
            return ["env", f"AGY_LOGIN_HINT={hint}", *cmd]
        return cmd

    @staticmethod
    def _identity_mismatch(prof: dict[str, Any], signed_email: str | None) -> bool:
        expected = str(prof.get("email") or "").strip().lower()
        actual = str(signed_email or "").strip().lower()
        return bool(expected and actual and expected != actual)

    @staticmethod
    def _pid_alive(pid: Any) -> bool:
        try:
            num = int(pid)
        except (TypeError, ValueError):
            return False
        if num <= 1:
            return False
        try:
            os.kill(num, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        except OSError:
            return False

    def _read_last_login_state(self, prof: dict[str, Any]) -> tuple[str, str] | None:
        if prof.get("mode") != "isolated":
            return None
        home_dir = prof.get("home_dir")
        if not home_dir:
            return None
        result_path = Path(str(home_dir)) / "last-login.json"
        if not result_path.is_file():
            return None
        try:
            data = json.loads(result_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(data, dict):
            return None
        if data.get("in_progress") is True:
            if self._pid_alive(data.get("pid")):
                return (
                    "正在登录中",
                    "登录终端已打开，请在浏览器完成 Google 授权并留意终端提示（如需选择计划编号或等待凭据写入）。",
                )
            return (
                "登录未完成",
                "上次登录终端在凭据写入前被提前关闭，请点击「重新授权」并等待终端显示退出码 0。",
            )
        if data.get("ok") is not False:
            return None
        rc = data.get("exit_code")
        raw_summary = str(data.get("summary") or "")
        verify_url = str(data.get("verify_url") or "").strip()
        if "account verification is required" in raw_summary.lower() or verify_url:
            return (
                "需验证 Google 账号",
                "该 Google 账号首次开通个人 Antigravity 套餐，需先完成 Google 账号验证（手机号/身份核验）。点击「重新授权」将自动在隔离浏览器打开验证页，完成后回终端按回车即可保存。",
            )
        summary = sanitize_text(raw_summary, 200)
        if data.get("interrupted") is True:
            detail = f"（停在：{summary}）" if summary else ""
            return (
                "登录未完成",
                f"上次登录终端被提前关闭{detail}，凭据未写入。请点击「重新授权」并等待终端完成。",
            )
        if summary:
            return ("登录未完成", f"上次登录未完成（退出码 {rc}）：{summary}。请处理后点击「重新授权」。")
        if rc is not None:
            return ("登录未完成", f"上次登录未完成（退出码 {rc}），凭据未写入。请点击「重新授权」并查看终端输出。")
        return None

    def _has_isolated_state(self, prof: dict[str, Any]) -> bool:
        if prof.get("mode") == "default":
            return AGY_BIN.is_file() or shutil.which("agy", path=enriched_env()["PATH"]) is not None
        home_dir = prof.get("home_dir")
        if not home_dir:
            return False
        base = Path(home_dir) / ".gemini"
        if (
            (base / "antigravity-cli" / "antigravity-oauth-token-unified").is_file()
            or (base / "antigravity-cli" / "antigravity-oauth-token").is_file()
            or (base / "jetski-standalone-oauth-token-unified").is_file()
            or (base / "antigravity-unified-session").is_file()
        ):
            return True
        return False

    def _probe_profile(self, prof: dict[str, Any], *, force: bool = False) -> dict[str, Any]:
        pid = str(prof["id"])
        now = time.time()
        with self._lock:
            cached = self._cache.get(pid)
        # Only cache signed-in usage; never hold logged_out for 120s so fresh OAuth logins show up immediately.
        if not force and cached and cached.get("signed_in") and (now - cached["checked_ts"]) < CACHE_TTL_SEC:
            return cached

        checked_iso = datetime.now(timezone.utc).isoformat()
        def failed(error: str | None = None, *, network: bool = False) -> dict[str, Any]:
            # Only an explicit sign-out or absent seat state warrants a login prompt.
            result = {
                "checked_ts": now, "checked_at": checked_iso, "signed_in": False,
                "signed_in_email": None, "five_hour": None, "weekly": None,
                "scoped": [], "models_desc": None, "error": error, "network": network,
            }
            with self._lock:
                self._cache[pid] = result
            return result

        if not PROFILE_RUNNER.is_file():
            return failed("缺少 agy-profile.sh 启动脚本")
        if not self._has_isolated_state(prof):
            if prof.get("mode") == "default":
                return failed("未找到 agy CLI，无法检查登录状态。")
            return failed()

        env = enriched_env()
        _transient_net_re = re.compile(
            r"\b(?:EOF|DNS|timeout|dial tcp|no such host|timed out|deadline exceeded|"
            r"connection (?:reset|refused)|network is unreachable|proxyconnect|TLS handshake)\b",
            re.I,
        )
        st = None
        combined = ""
        m = None
        for attempt in range(2):
            try:
                st = self._run_isolated_cmd(self._runner_cmd(prof, "login", "--status"), timeout=18, env=env)
            except subprocess.TimeoutExpired:
                return failed("登录检查超时，稍后自动重试。", network=True)
            except OSError:
                return failed("无法运行 agy 登录检查，请检查 CLI 安装和权限。")

            combined = f"{st.stdout}\n{st.stderr}"
            m = _SIGNED_IN_RE.search(combined)
            if st.returncode == 0 and m:
                break
            if re.search(r"(?im)^(?:error: *)?(?:not signed in|not logged in|signed out)\b|\binvalid_grant\b", combined):
                return failed()
            if _transient_net_re.search(combined):
                if attempt == 0:
                    time.sleep(0.6)
                    continue
                return failed("无法连接 Google 验证登录，请检查网络或代理。恢复后将自动重试。", network=True)
            return failed("无法确认登录状态，请检查 agy CLI 或稍后刷新。")

        assert st is not None and m is not None

        signed_email = m.group(1).strip()
        five_hour = None
        weekly = None
        scoped: list[QuotaWindow] = []
        models_desc = None
        usage_err = None
        try:
            uproc = self._run_isolated_cmd(self._runner_cmd(prof, "usage", "--json"), timeout=22, env=env)
            if uproc.returncode == 0:
                parsed = parse_agy_usage_json(uproc.stdout)
                if parsed["ok"]:
                    five_hour = parsed["five_hour"]
                    weekly = parsed["weekly"]
                    scoped = parsed["scoped"]
                    models_desc = parsed["models_desc"]
                else:
                    usage_err = "已登录，但未能解析 agy usage 返回结构"
            else:
                usage_err = sanitize_text(uproc.stderr or uproc.stdout or f"usage exit {uproc.returncode}", 160)
        except Exception as exc:
            usage_err = sanitize_text(str(exc), 160)

        result = {
            "checked_ts": now,
            "checked_at": checked_iso,
            "signed_in": True,
            "signed_in_email": signed_email,
            "five_hour": five_hour,
            "weekly": weekly,
            "scoped": scoped,
            "models_desc": models_desc,
            "error": usage_err,
        }
        with self._lock:
            self._cache[pid] = result
        return result

    def _detect_local_app(self) -> dict[str, Any]:
        desktop = Path.home() / ".local/share/applications/antigravity.desktop"
        opt_dir = Path.home() / ".local/opt"
        install_path: str | None = None
        if opt_dir.is_dir():
            for child in sorted(opt_dir.glob("antigravity*"), reverse=True):
                install_path = str(child)
                break
        return {
            "desktop_entry_present": desktop.is_file(),
            "detected_path": install_path,
            "cli_present": AGY_BIN.is_file(),
        }

    def get_snapshot(self, *, force_refresh: bool = False, mask_emails: bool = True) -> dict[str, Any]:
        reg = self._load_registry()
        profiles: list[dict[str, Any]] = reg.get("profiles") or []
        current_id = str(reg.get("current_id") or "personal")
        strategy = str(reg.get("strategy") or DEFAULT_STRATEGY)
        if strategy not in VALID_STRATEGIES:
            strategy = DEFAULT_STRATEGY
        sched_status = self._probe_scheduler()
        per_acc_live = (sched_status or {}).get("per_account") or {}

        probed_map: dict[str, dict[str, Any]] = {}
        if profiles:
            with self._snap_lock:
                with ThreadPoolExecutor(max_workers=min(len(profiles), 3)) as pool:
                    futs = {str(p["id"]): pool.submit(self._probe_profile, p, force=force_refresh) for p in profiles}
                    for pid, fut in futs.items():
                        try:
                            probed_map[pid] = fut.result(timeout=40)
                        except Exception:
                            with self._lock:
                                self._cache.pop(pid, None)
                            probed_map[pid] = {
                                "checked_at": datetime.now(timezone.utc).isoformat(),
                                "signed_in": False,
                                "signed_in_email": None,
                                "five_hour": None,
                                "weekly": None,
                                "scoped": [],
                                "models_desc": None,
                                "error": "登录检查未完成，请稍后刷新。",
                            }

        accounts: list[dict[str, Any]] = []
        alerts: list[dict[str, Any]] = []
        current_name: str | None = None
        recommended_name: str | None = None
        best_weekly = -1.0
        registry_dirty = False

        for prof in profiles:
            pid = str(prof["id"])
            pr = probed_map.get(pid) or {}
            signed_in = bool(pr.get("signed_in"))
            signed_in_email = str(pr.get("signed_in_email") or "").strip()
            if signed_in and signed_in_email and not str(prof.get("email") or "").strip():
                prof["email"] = signed_in_email
                if signed_in_email.lower().endswith("@gmail.com") and prof.get("plan") == "Gemini Team Standard":
                    prof["plan"] = "Google Personal"
                registry_dirty = True
            email = signed_in_email or prof.get("email") or ""
            m_email = mask_email(email) if email else "未设置邮箱"
            display_email = m_email if mask_emails else (email or "未设置邮箱")
            enabled = bool(prof.get("enabled", True))
            in_scheduler = bool(prof.get("in_scheduler", True))
            is_current = pid == current_id
            if is_current:
                current_name = str(prof.get("name") or pid)

            five_hour: QuotaWindow | None = pr.get("five_hour")
            weekly: QuotaWindow | None = pr.get("weekly")
            scoped: list[QuotaWindow] = pr.get("scoped") or []

            error_reason: str | None = None
            if not signed_in and pr.get("error"):
                status = "unknown"
                status_label = "网络异常" if pr.get("network") else "登录状态未知"
                error_reason = pr["error"]
            elif not signed_in:
                status = "logged_out"
                last_login_state = self._read_last_login_state(prof)
                if last_login_state:
                    status_label, error_reason = last_login_state
                else:
                    status_label = "待登录授权"
                    error_reason = "尚未登录或授权已失效，请点击「重新授权」完成登录。"
            elif self._identity_mismatch(prof, pr.get("signed_in_email")):
                status = "unknown"
                status_label = "登录了错误账号"
                five_hour = None
                weekly = None
                scoped = []
                error_reason = (
                    f"该席位应登录 {prof.get('email')}，但当前授权的是 {pr.get('signed_in_email')}，"
                    "已隐藏错误账号的额度并排除在调度之外。请点击「重新授权」，"
                    "在弹出的全新无痕浏览器窗口里选择正确的企业邮箱。"
                )
            elif not enabled:
                status = "disabled"
                status_label = "已停用"
                error_reason = "已在账号中枢手动停用该账号。"
            else:
                rem_5h = five_hour.remaining_percent if (five_hour and five_hour.known) else None
                rem_wk = weekly.remaining_percent if (weekly and weekly.known) else None
                min_rem = min([x for x in (rem_5h, rem_wk) if x is not None], default=None)
                if min_rem is not None and min_rem <= 0:
                    status = "exhausted"
                    status_label = "额度耗尽"
                    error_reason = "当前窗口可用额度已耗尽，等待窗口自动重置。"
                elif min_rem is not None and min_rem <= 20:
                    status = "warning"
                    status_label = "余额偏低"
                    error_reason = f"当前窗口剩余额度较低（{min_rem:.0f}%），建议切换其他团队席位。"
                else:
                    status = "available"
                    status_label = "可用"
                if pr.get("error"):
                    error_reason = pr["error"]
                if status in ("available", "warning") and in_scheduler:
                    score = rem_wk if rem_wk is not None else 50.0
                    if score > best_weekly:
                        best_weekly = score
                        recommended_name = str(prof.get("name") or pid)

            note = self.store.get_note("antigravity", pid)
            if not note:
                note = str(prof.get("default_note") or "")
            if pr.get("models_desc") and "Hydrogen" in pr["models_desc"] and "Neon" not in pr["models_desc"]:
                if not error_reason:
                    error_reason = "当前席位仅开放 Gemini 4 Hydrogen（高阶模型受限于账号层级或试用政策）。"

            live_info = per_acc_live.get(pid) or {}
            rec = AccountRecord(
                platform="antigravity",
                id=pid,
                slot=prof.get("slot"),
                alias=str(prof.get("alias") or pid),
                name=str(prof.get("name") or pid),
                note=note,
                email=email or None,
                masked_email=m_email,
                plan=str(prof.get("plan") or "Gemini Team Standard"),
                five_hour=five_hour or QuotaWindow(known=False, label="5小时"),
                weekly=weekly or QuotaWindow(known=False, label="周额度"),
                scoped_windows=[sw.to_dict() for sw in scoped],
                credits_balance=None,
                credits_supported=False,
                status=status,
                status_label=status_label,
                error_reason=error_reason,
                is_current=is_current,
                in_scheduler=in_scheduler,
                enabled=enabled,
                paused=not enabled,
                priority=prof.get("slot"),
                active_sessions=int(live_info.get("active_sessions") or 0),
                last_used_at=live_info.get("last_used_at"),
                updated_at=pr.get("checked_at"),
                capabilities={
                    "refresh": True,
                    "reauth": True,
                    "set_current": True,
                    "edit_note": True,
                    "toggle_scheduler": True,
                    "toggle_enabled": True,
                    "remove": not bool(prof.get("builtin")),
                    "open_terminal": True,
                    "open_desktop_app": True,
                },
                meta={
                    "mode": prof.get("mode"),
                    "home_dir": prof.get("home_dir"),
                    "models_desc": pr.get("models_desc"),
                },
            )
            accounts.append(rec.to_dict(mask_emails=mask_emails))

        if registry_dirty:
            self._save_registry(reg)

        # Push fresh account health & quotas to the live Antigravity scheduler daemon if running
        if sched_status is not None:
            _sched_http("POST", "/api/sync-accounts", {"accounts": accounts}, port=AGY_SCHED_PORT, timeout=1.2)

        unverified = [
            a for a in accounts
            if a["status"] == "unknown" and not probed_map[a["id"]].get("signed_in")
        ]
        if unverified:
            all_network = all(probed_map[a["id"]].get("network") for a in unverified)
            detail = unverified[0]["error_reason"] if all_network else "请在账号页查看各账号的检查结果。"
            alerts.append({
                "id": "antigravity-login-unverified",
                "platform": "antigravity",
                "severity": "warn",
                "title": f"Antigravity 有 {len(unverified)} 个账号暂时无法验证登录",
                "detail": detail + " 这些账号未计入本次可用账号数。",
                "timestamp": datetime.now(timezone.utc).isoformat(),
            })

        unauth_team = [a for a in accounts if a["status"] == "logged_out"]
        if unauth_team:
            names = "、".join(a["name"] for a in unauth_team[:5])
            alerts.append(
                {
                    "id": "antigravity-unauth-seats",
                    "platform": "antigravity",
                    "severity": "warn",
                    "title": f"Antigravity 有 {len(unauth_team)} 个账号待登录授权",
                    "detail": f"{names} 可在 Antigravity 账号页点击「重新授权」逐个完成 Google OAuth 登录并自动读取额度。",
                    "account_id": unauth_team[0]["id"],
                    "account_name": unauth_team[0]["name"],
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "action_label": "去授权登录",
                    "action_type": "reauth",
                }
            )

        if agy_dispatcher_replaced():
            alerts.append(
                {
                    "id": "antigravity-dispatcher-replaced",
                    "platform": "antigravity",
                    "severity": "warn",
                    "title": "~/.local/bin/agy 不再是中枢转交脚本",
                    "detail": "它现在是官方程序（可能被自动更新覆盖），直接运行 agy 会绕过中枢、用默认席位。"
                    "请把它移到 ~/.local/bin/agy.real 并恢复转交脚本。",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }
            )

        local_env = self._detect_local_app()
        sched_running = sched_status is not None
        if not sched_running:
            alerts.append(
                {
                    "id": "antigravity-scheduler-stopped",
                    "platform": "antigravity",
                    "severity": "info",
                    "title": "Antigravity 并发调度服务 (AGU) 当前未运行",
                    "detail": "本地回环调度器 127.0.0.1:4319 未启动；可在总览或调度中心一键启动以支持 agu / agud 多席位并发负载均衡。",
                    "action_label": "启动 AGU 服务",
                    "action_type": "start_service",
                }
            )

        service = ServiceState(
            id="antigravity-scheduler",
            name="Antigravity 并发调度 (AGU)",
            platform="antigravity",
            managed_by_hub=True,
            installed=bool(local_env["cli_present"]),
            running=sched_running,
            pid=int(sched_status["pid"]) if sched_running and sched_status.get("pid") else None,
            endpoint=f"http://{AGY_SCHED_HOST}:{AGY_SCHED_PORT}",
            port=AGY_SCHED_PORT,
            uptime_seconds=float(sched_status["uptime_seconds"]) if sched_running and sched_status.get("uptime_seconds") is not None else None,
            memory_mb=float(sched_status["memory_mb"]) if sched_running and sched_status.get("memory_mb") is not None else None,
            version=self.version,
            detail="独立本地回环并发调度守护进程（agu / agud），按并发负载与剩余额度自动分配隔离席位",
            can_control=True,
        )

        available_count = sum(1 for a in accounts if a["status"] in ("available", "warning"))
        in_sched_count = sum(1 for a in accounts if a["in_scheduler"] and a["enabled"])
        total_conc = int((sched_status or {}).get("concurrency") or 0)
        last_used_candidates = [a["last_used_at"] for a in accounts if a.get("last_used_at")]
        last_call = max(last_used_candidates) if last_used_candidates else None

        return {
            "platform": self.descriptor(),
            "accounts": accounts,
            "services": [service.to_dict()],
            "scheduler": {
                "platform": "antigravity",
                "service": service.to_dict(),
                "current_strategy": strategy,
                "strategies": [
                    {
                        "id": "session_sticky",
                        "label": "会话粘性（默认，ai-hub-launch）",
                        "description": "新会话优先分给在用会话最少且剩余额度更高的席位（再按席位顺序）；会话内固定不换号，剩余额度低于 10% 的席位不再分配新会话。",
                        "group": "antigravity",
                    },
                    {
                        "id": "concurrent_balance",
                        "label": "多分支并发负载均衡（agud）",
                        "description": "对标 CU 多分支与 GUD 并发轮询：将并发终端和任务优先分配给当前并发最低且剩余额度最高的可用席位。",
                        "group": "antigravity",
                    },
                    {
                        "id": "sticky_priority",
                        "label": "优先级粘性轮换（agu）",
                        "description": "对标 CU 粘性轮换与 GU 会话优先：优先集中使用首选健康席位，余额低于 10% 或限流时自动切换下一席位。",
                        "group": "antigravity",
                    },
                    {
                        "id": "weekly_headroom",
                        "label": "周剩余额度优先",
                        "description": "每次分配自动挑选周剩余额度最高的健康席位，并按模型能力自动过滤不支持的试用席位。",
                        "group": "antigravity",
                    },
                    {
                        "id": "manual_current",
                        "label": "固定单号",
                        "description": "锁定界面指定的当前 Antigravity 账号，不自动切换其他席位。",
                        "group": "antigravity",
                    },
                ],
                "settings": {"current_id": current_id},
                "current_account": current_name,
                "recommended_account": recommended_name,
                "active_accounts": list((sched_status or {}).get("active_accounts") or []),
                "concurrency": total_conc,
                "branch_pins": list((sched_status or {}).get("leases") or [])[:24],
                "notes": [
                    "已接入本机主账号与独立隔离多席位（可通过右上角「添加账号」继续登记任意多个隔离账号）。",
                    "命令行支持 `agu`（按当前策略调度，触顶自动生成零 Token 交接记忆并切换下一个健康席位）、`agu next`（手动带记忆换号）和 `agud`（并发负载均衡），完全独立于 Claude (CU) 与 GPT (GCAM)。",
                    "自动按模型权限过滤：请求 Neon / Carbon / Claude 时自动路由至支持该模型的席位；Hydrogen / 默认任务则在全部已登录席位间并发分摊。",
                ],
            },
            "alerts": alerts,
            "summary": {
                "total": len(accounts),
                "available": available_count,
                "in_scheduler": in_sched_count,
                "current_account": current_name,
                "recommended_account": recommended_name,
                "active_sessions": total_conc,
                "last_used_at": last_call,
                "service_running": sched_running,
            },
            "error": None,
        }

    # --- Account & Platform Actions ---
    def account_action(self, account_id: str, action: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = payload or {}
        reg = self._load_registry()
        prof = self._find_profile(reg, account_id)

        if action == "refresh":
            self._probe_profile(prof, force=True)
            self.store.record_audit("antigravity", f"已刷新 Antigravity 账号 {prof['name']} 只读额度", account=prof["name"])
            return {"ok": True, "message": f"已刷新 {prof['name']} 的登录与只读额度状态。"}

        if action == "set_note":
            note = str(payload.get("note", "")).strip()
            self.store.set_note("antigravity", account_id, note)
            self.store.record_audit("antigravity", f"更新 Antigravity 账号 {prof['name']} 备注", account=prof["name"])
            return {"ok": True, "message": f"已保存 {prof['name']} 的备注。"}

        if action == "set_current":
            reg["current_id"] = prof["id"]
            self._save_registry(reg)
            self.store.record_audit("antigravity", f"将 Antigravity 当前账号设为 {prof['name']}", account=prof["name"])
            return {"ok": True, "message": f"已将 {prof['name']} 设为 Antigravity 当前账号。"}

        if action in ("enable", "resume"):
            prof["enabled"] = True
            self._save_registry(reg)
            self.store.record_audit("antigravity", f"启用 Antigravity 账号 {prof['name']}", account=prof["name"])
            return {"ok": True, "message": f"已启用 {prof['name']}。"}

        if action in ("disable", "pause"):
            prof["enabled"] = False
            self._save_registry(reg)
            self.store.record_audit("antigravity", f"停用 Antigravity 账号 {prof['name']}", account=prof["name"])
            return {"ok": True, "message": f"已停用 {prof['name']}。"}

        if action == "join_scheduler":
            prof["in_scheduler"] = True
            self._save_registry(reg)
            self.store.record_audit("antigravity", f"{prof['name']} 加入 Antigravity 调度池", account=prof["name"])
            return {"ok": True, "message": f"{prof['name']} 已加入调度池。"}

        if action == "leave_scheduler":
            prof["in_scheduler"] = False
            self._save_registry(reg)
            self.store.record_audit("antigravity", f"{prof['name']} 退出 Antigravity 调度池", account=prof["name"])
            return {"ok": True, "message": f"{prof['name']} 已退出调度池。"}

        if action == "reauth":
            with self._lock:
                self._cache.pop(str(prof["id"]), None)
            email_hint = prof.get("email") or prof["name"]
            cmd = self._login_cmd(prof)
            launch_in_terminal(cmd, title=f"Antigravity 登录 · {email_hint}", hold_after=True)
            self.store.record_audit("antigravity", f"打开隔离终端为 {prof['name']} 执行 agy login", account=prof["name"])
            return {
                "ok": True,
                "message": f"已在独立隔离终端启动 {prof['name']}（{email_hint}）登录流程，完成后点击「刷新只读状态」即可查看额度。",
            }

        if action == "open_terminal":
            cmd = self._runner_cmd(prof)
            launch_in_terminal(cmd, title=f"Antigravity CLI · {prof['name']}", hold_after=False)
            self.store.record_audit("antigravity", f"使用 {prof['name']} 打开 Antigravity 终端", account=prof["name"])
            return {"ok": True, "message": f"已使用 {prof['name']} 的独立隔离环境启动 Antigravity 终端。"}

        if action == "open_desktop_app":
            self._launch_desktop_app_for_profile(prof)
            self.store.record_audit("antigravity", f"使用 {prof['name']} 启动 Antigravity 桌面端", account=prof["name"])
            scope = "本机主账号环境" if prof.get("mode") == "default" else "独立隔离环境（不与主账号串号）"
            return {"ok": True, "message": f"已为 {prof['name']} 启动 Antigravity 桌面端（{scope}）。"}

        if action == "remove":
            if prof.get("builtin"):
                raise AdapterError("本机个人主账号不可移除，如需暂停可选择停用。")
            reg["profiles"] = [p for p in reg["profiles"] if str(p.get("id")) != str(account_id)]
            if reg.get("current_id") == account_id:
                reg["current_id"] = "personal"
            self._save_registry(reg)
            with self._lock:
                self._cache.pop(str(account_id), None)
            self.store.record_audit("antigravity", f"从账号中枢移除 Antigravity 账号 {prof['name']}（保留本地目录）", account=prof["name"])
            return {"ok": True, "message": f"已从列表中移除 {prof['name']}（本地隔离目录未删除）。"}

        raise AdapterError(f"不支持的 Antigravity 账号操作：{action}")

    def platform_action(self, action: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = payload or {}
        if action == "add_account":
            reg = self._load_registry()
            profiles = reg.get("profiles") or []
            used_slots = {int(p.get("slot") or 0) for p in profiles}
            next_slot = max(used_slots, default=0) + 1
            raw_name = str(payload.get("name") or "").strip()
            raw_email = str(payload.get("email") or "").strip()
            pid = re.sub(r"[^a-zA-Z0-9_-]+", "-", raw_name.lower()).strip("-") if raw_name else f"agy{next_slot:02d}"
            existing_ids = {str(p.get("id")) for p in profiles}
            while pid in existing_ids:
                next_slot += 1
                pid = f"agy{next_slot:02d}"
            home_dir = str(AGY_PROFILES_ROOT / pid)
            new_prof = {
                "id": pid,
                "slot": next_slot,
                "name": raw_name or pid,
                "alias": pid,
                "email": raw_email or "",
                "plan": str(payload.get("plan") or "Gemini Team Standard"),
                "mode": "isolated",
                "home_dir": home_dir,
                "builtin": False,
                "enabled": True,
                "in_scheduler": True,
                "default_note": "新增隔离 Antigravity 账号",
            }
            profiles.append(new_prof)
            reg["profiles"] = profiles
            self._save_registry(reg)
            try:
                ensure_seat_hooks(Path(home_dir))
            except OSError:
                pass
            launch_in_terminal(
                self._login_cmd(new_prof),
                title=f"Antigravity 登录 · {new_prof['name']}",
                hold_after=True,
            )
            self.store.record_audit("antigravity", f"新增 Antigravity 隔离账号 {new_prof['name']} 并启动登录", account=new_prof["name"])
            return {"ok": True, "message": f"已登记隔离账号 {new_prof['name']} 并打开终端登录，完成后点击刷新即可显示额度。"}

        if action == "launch_terminal":
            concurrent = bool(payload.get("concurrent", False))
            cmd_name = "agud" if concurrent else "agu"
            exe = shutil.which(cmd_name, path=enriched_env()["PATH"])
            if exe:
                argv = [exe]
            else:
                argv = [
                    "/usr/bin/python3",
                    "-m",
                    "hub.agy_scheduler",
                    "run",
                    *(["--strategy", "concurrent_balance"] if concurrent else []),
                ]
            launch_in_terminal(
                argv,
                title=f"Antigravity 并发调度终端（{cmd_name}）",
                hold_after=False,
                cwd=Path.home(),
            )
            self.store.record_audit("antigravity", f"通过 {cmd_name} 启动 Antigravity 调度终端")
            return {"ok": True, "message": f"已通过 {cmd_name} 按当前调度策略启动 Antigravity 终端。"}

        if action == "launch_desktop_app":
            strategy = str(payload.get("strategy") or "").strip() or None
            account_id = str(payload.get("account_id") or "").strip() or None
            pick_res = _sched_http(
                "POST",
                "/api/pick",
                {"strategy": strategy, "account_id": account_id},
                port=AGY_SCHED_PORT,
                timeout=2.0,
            )
            picked: dict[str, Any] | None = None
            reason = ""
            if pick_res and pick_res[0] == 200 and pick_res[1].get("ok"):
                picked = pick_res[1].get("account")
                reason = str(pick_res[1].get("reason") or "")
            else:
                from ..agy_scheduler import AgySchedulerEngine

                snap = self.get_snapshot(force_refresh=False)
                eng = AgySchedulerEngine(self.store)
                eng.sync_accounts(snap.get("accounts") or [])
                local_pick = eng.pick_seat(strategy=strategy, account_id=account_id)
                if not local_pick.get("ok"):
                    raise AdapterError(str(local_pick.get("error") or "没有可用的 Antigravity 席位可启动桌面端"))
                picked = local_pick.get("account")
                reason = str(local_pick.get("reason") or "")

            if not isinstance(picked, dict) or not picked.get("id"):
                raise AdapterError("未能选出可用的 Antigravity 席位。")
            reg = self._load_registry()
            prof = self._find_profile(reg, str(picked["id"]))
            self._launch_desktop_app_for_profile(prof)
            self.store.record_audit(
                "antigravity",
                f"按调度策略使用 {prof['name']} 启动 Antigravity 桌面端",
                detail=reason,
                account=prof["name"],
            )
            suffix = f"（{reason}）" if reason else ""
            return {"ok": True, "message": f"已按当前策略为 {prof['name']} 启动 Antigravity 桌面端{suffix}。"}

        raise AdapterError(f"不支持的 Antigravity 平台操作：{action}")

    def scheduler_action(self, action: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = payload or {}
        if action == "set_strategy":
            strategy = str(payload.get("strategy") or DEFAULT_STRATEGY)
            if strategy not in VALID_STRATEGIES:
                raise AdapterError(f"不支持的 Antigravity 调度策略：{strategy}")
            reg = self._load_registry()
            reg["strategy"] = strategy
            self._save_registry(reg)
            _sched_http("POST", "/api/strategy", {"strategy": strategy}, port=AGY_SCHED_PORT, timeout=1.5)
            self.store.record_audit("antigravity", f"切换 Antigravity 调度策略为 {strategy}")
            return {"ok": True, "message": "已更新 Antigravity 调度策略。"}
        raise AdapterError(f"不支持的 Antigravity 调度操作：{action}")

    def _start_scheduler_daemon(self) -> dict[str, Any]:
        if self._probe_scheduler() is not None:
            return {"ok": True, "message": "Antigravity 并发调度服务 (AGU) 已在运行中。"}
        env = enriched_env({"PYTHONPATH": str(PROJECT_ROOT)})
        if AGY_SCHED_UNIT_FILE.is_file() and shutil.which("systemctl"):
            # Installed (login-enabled) unit: a transient systemd-run unit of the same name would be refused.
            subprocess.run(
                ["systemctl", "--user", "start", "ai-account-hub-agy-scheduler.service"],
                capture_output=True,
                timeout=8,
                check=False,
            )
        elif shutil.which("systemd-run"):
            subprocess.run(
                ["systemctl", "--user", "reset-failed", "ai-account-hub-agy-scheduler.service"],
                capture_output=True,
                timeout=3,
                check=False,
            )
            subprocess.run(
                [
                    "systemd-run",
                    "--user",
                    "--unit=ai-account-hub-agy-scheduler",
                    "--collect",
                    "--property=Description=Antigravity 并发调度服务 (AGU)",
                    f"--setenv=PYTHONPATH={PROJECT_ROOT}",
                    f"--setenv=PATH={env['PATH']}",
                    "/usr/bin/python3",
                    "-m",
                    "hub.agy_scheduler",
                    "serve",
                ],
                capture_output=True,
                text=True,
                timeout=8,
                check=False,
            )
        else:
            subprocess.Popen(
                ["/usr/bin/python3", "-m", "hub.agy_scheduler", "serve"],
                cwd=str(PROJECT_ROOT),
                env=env,
                start_new_session=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        for _ in range(20):
            if self._probe_scheduler() is not None:
                # Immediately push cached account health to daemon
                try:
                    snap = self.get_snapshot(force_refresh=False)
                    _sched_http("POST", "/api/sync-accounts", {"accounts": snap["accounts"]}, port=AGY_SCHED_PORT, timeout=1.5)
                except Exception:
                    pass
                self.store.record_audit("antigravity", "已启动 Antigravity 并发调度服务 (AGU :4319)")
                return {"ok": True, "message": "已启动 Antigravity 并发调度服务（127.0.0.1:4319）。"}
            time.sleep(0.15)
        raise AdapterError("Antigravity 并发调度服务启动超时，请检查本机 4319 端口。")

    def _stop_scheduler_daemon(self) -> dict[str, Any]:
        st = self._probe_scheduler()
        if st is None:
            return {"ok": True, "message": "Antigravity 并发调度服务原本未运行。"}
        _sched_http("POST", "/api/shutdown", {}, port=AGY_SCHED_PORT, timeout=2.0)
        if shutil.which("systemctl"):
            subprocess.run(
                ["systemctl", "--user", "stop", "ai-account-hub-agy-scheduler.service"],
                capture_output=True,
                timeout=5,
                check=False,
            )
        for _ in range(15):
            if self._probe_scheduler() is None:
                self.store.record_audit("antigravity", "已停止 Antigravity 并发调度服务 (AGU)")
                return {"ok": True, "message": "已停止 Antigravity 并发调度服务（不影响 Claude / GPT 服务与已有账号登录态）。"}
            time.sleep(0.15)
        raise AdapterError("停止 Antigravity 并发调度服务超时。")

    def service_action(self, action: str) -> dict[str, Any]:
        if action == "start":
            return self._start_scheduler_daemon()
        if action == "stop":
            return self._stop_scheduler_daemon()
        if action == "restart":
            self._stop_scheduler_daemon()
            return self._start_scheduler_daemon()
        raise AdapterError(f"不支持的 Antigravity 服务操作：{action}")

    def get_logs(self, *, limit: int = 80) -> list[dict[str, Any]]:
        logs = [item.to_dict() for item in self.store.read_audit_logs(limit=limit * 2) if item.platform == "antigravity"]
        sched = self._probe_scheduler()
        if sched and isinstance(sched.get("events"), list):
            logs.extend(sched["events"])
        logs.sort(key=lambda x: str(x.get("timestamp") or ""), reverse=True)
        return logs[:limit]
