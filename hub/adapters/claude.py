"""Claude Platform Adapter — unifies CCAM (account manager) + CU (claude-unlimited scheduler)."""

from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
import http.client
import json
import math
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import threading
import time
import tomllib
from typing import Any

from ..models import (
    AccountRecord,
    AlertItem,
    LogEntry,
    QuotaWindow,
    ServiceState,
    mask_email,
    parse_iso_time,
    sanitize_text,
    to_iso,
)
from ..claude_pin import binding
from ..claude_guard import build_guarded_launch_argv, collect_guard_status
from ..store import HubStore
from ..terminal import enriched_env, launch_in_terminal
from .base import AdapterError, PlatformAdapter

CCAM_CONFIG_PATH = Path.home() / ".config/ccam/config.toml"
CCAM_STATE_DIR = Path.home() / ".local/state/ccam"
CCAM_USAGE_DIR = CCAM_STATE_DIR / "usage"
CCAM_LOCKS_DIR = CCAM_STATE_DIR / "locks"
CCAM_PROFILES_DIR = Path.home() / ".local/share/ccam/profiles"
CLAUDE_MAIN_DIR = Path.home() / ".claude"

CU_APP_DIR = Path.home() / ".claude-unlimited"
CU_CONFIG_PATH = CU_APP_DIR / "config.json"
CU_RUNTIME_PATH = CU_APP_DIR / "runtime_state.json"
CU_DB_PATH = CU_APP_DIR / "claude_unlimited.db"
CU_ERR_LOG = CU_APP_DIR / "logs/daemon.err.log"
CU_VENV_PYTHON = Path.home() / ".local/share/claude-unlimited/venv/bin/python3"
CU_PORT = 4317
CU_HOST = "127.0.0.1"

CCAM_STRATEGIES = [
    {
        "id": "headroom",
        "label": "剩余优先 (headroom)",
        "description": "优先选用 5 小时窗口已用百分比最低的可用账号。",
        "group": "ccam",
    },
    {
        "id": "weekly-reset",
        "label": "分散使用 (weekly-reset)",
        "description": "在 5 小时余量超 60% 的账号中优先消耗每周最早重置的账号，并避开高负载账号。",
        "group": "ccam",
    },
    {
        "id": "drain",
        "label": "用完再切 (drain)",
        "description": "集中使用每周最早重置的账号，直到满额后再切换到下一个。",
        "group": "ccam",
    },
    {
        "id": "balance",
        "label": "周额均衡 (balance)",
        "description": "优先消耗本周剩余额度最多且即将浪费的账号。",
        "group": "ccam",
    },
    {
        "id": "expiring",
        "label": "即将重置优先 (expiring)",
        "description": "优先选用 5 小时窗口最快重置的可用账号。",
        "group": "ccam",
    },
]

CU_STRATEGIES = [
    {
        "id": "sticky_priority",
        "label": "优先级粘性轮换",
        "description": "按优先级固定使用首选可用账号以保持 Prompt 缓存命中，达到阈值或满额时自动无缝切换。",
        "group": "cu",
    },
    {
        "id": "distribute",
        "label": "多分支负载均衡",
        "description": "将主代理与每个子代理分配到当前负载最低的可用账号，并按分支固定缓存。",
        "group": "cu",
    },
]

_STRATEGY_RE = re.compile(r"^auto_strategy\s*=.*$", re.M)
_AUTO_SWITCH_RE = re.compile(r"^auto_switch\s*=.*$", re.M)


class _BurnTracker:
    """Lightweight live token-burn tracker adapted from ccam-board/burn.py."""

    TAU = 30.0

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._files: dict[Path, list[Any]] = {}
        self._ema: dict[str, tuple[float, float]] = {}
        self._quota: dict[str, deque[tuple[float, float]]] = {}

    @staticmethod
    def _config_dir(name: str) -> Path:
        return CLAUDE_MAIN_DIR if name == "main" else CCAM_PROFILES_DIR / name

    @staticmethod
    def _pid_start(pid: int) -> int | None:
        try:
            fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
            return int(fields[19]) if fields[0] not in ("Z", "X") else None
        except (OSError, IndexError, ValueError):
            return None

    def _owners(self, names: list[str]) -> dict[Path, str]:
        best: dict[Path, tuple[int, str]] = {}
        for name in names:
            sess_dir = self._config_dir(name) / "sessions"
            if not sess_dir.is_dir():
                continue
            for meta in sess_dir.glob("*.json"):
                try:
                    data = json.loads(meta.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                since = self._pid_start(int(data.get("pid") or 0))
                if since is None:
                    continue
                slug = re.sub(r"[^A-Za-z0-9]", "-", str(data.get("cwd") or ""))
                path = self._config_dir(name) / "projects" / slug / f"{data.get('sessionId')}.jsonl"
                if not path.exists():
                    continue
                key = path.resolve()
                if key not in best or since > best[key][0]:
                    best[key] = (since, name)
        return {p: owner for p, (_s, owner) in best.items()}

    def _read_new(self, path: Path) -> int:
        try:
            size = path.stat().st_size
        except OSError:
            return 0
        state = self._files.get(path)
        if state is None:
            self._files[path] = [size, {}]
            return 0
        offset, seen = state
        if size <= offset:
            state[0] = size
            return 0
        try:
            with open(path, "rb") as fh:
                fh.seek(offset)
                chunk = fh.read(min(size - offset, 2_000_000))
        except OSError:
            return 0
        end = chunk.rfind(b"\n") + 1
        state[0] = offset + end
        gained = 0
        for line in chunk[:end].splitlines():
            if b'"usage"' not in line:
                continue
            try:
                msg = json.loads(line).get("message") or {}
            except (json.JSONDecodeError, AttributeError):
                continue
            usage = msg.get("usage")
            if not isinstance(usage, dict):
                continue
            tokens = (
                int(usage.get("input_tokens") or 0)
                + int(usage.get("output_tokens") or 0)
                + int(usage.get("cache_creation_input_tokens") or 0)
            )
            key = msg.get("id") or line[:80]
            prev = seen.get(key, 0)
            gained += max(tokens - prev, 0)
            seen[key] = max(tokens, prev)
        return gained

    def sample(self, names: list[str]) -> dict[str, float]:
        with self._lock:
            now = time.monotonic()
            owners = self._owners(names)
            rates: dict[str, float] = {}
            for name in names:
                gained = sum(self._read_new(p) for p, owner in owners.items() if owner == name)
                last_t, rate = self._ema.get(name, (now, 0.0))
                rate = rate * math.exp(-max(now - last_t, 0.0) / self.TAU) + gained / self.TAU
                self._ema[name] = (now, rate)
                rates[name] = round(rate, 1)
            return rates

    def note_quota(self, name: str, used_percent: float) -> float | None:
        with self._lock:
            now = time.monotonic()
            pts = self._quota.setdefault(name, deque())
            pts.append((now, used_percent))
            while pts and now - pts[0][0] > 600:
                pts.popleft()
            if len(pts) < 2:
                return None
            (t0, p0), (t1, p1) = pts[0], pts[-1]
            if t1 - t0 < 60 or p1 <= p0 or p1 >= 100:
                return None
            per_min = (p1 - p0) / ((t1 - t0) / 60.0)
            return round((100.0 - p1) / per_min, 1)


def _window_from_used(
    used_percent: float | None,
    resets_at: str | None,
    *,
    known: bool = True,
    minutes: int | None = None,
    label: str = "",
) -> QuotaWindow:
    if used_percent is None or not known:
        return QuotaWindow(
            remaining_percent=None,
            used_percent=None,
            resets_at=to_iso(resets_at),
            window_minutes=minutes,
            known=False,
            label=label,
        )
    clamped = max(0.0, min(100.0, float(used_percent)))
    return QuotaWindow(
        remaining_percent=round(max(0.0, 100.0 - clamped), 1),
        used_percent=round(clamped, 1),
        resets_at=to_iso(resets_at),
        window_minutes=minutes,
        known=True,
        label=label,
    )


class ClaudeAdapter(PlatformAdapter):
    """Unified Claude adapter backed by local CCAM CLI + CU (claude-unlimited) daemon."""

    platform_id = "claude"
    display_name = "Claude"
    brand_icon = "/brands/claude.svg"
    brand_color = "#D97757"
    status = "active"
    version = "1.0.0"
    description = "整合 CCAM 账号管理与 Claude Unlimited (CU) 本地调度代理"

    def __init__(self, store: HubStore) -> None:
        self.store = store
        self._burn = _BurnTracker()
        self._csrf_lock = threading.Lock()
        self._csrf_token: str | None = None
        self._guard_cache: tuple[float, dict[str, Any]] | None = None
        self._last_live_usage_ts: float = 0.0
        self._next_reset_ts: float | None = None

    def _get_guard_status(self, *, live: bool = False) -> dict[str, Any]:
        now = time.monotonic()
        if not live and self._guard_cache is not None and (now - self._guard_cache[0]) < 15.0:
            return dict(self._guard_cache[1])
        status = collect_guard_status(live=live, store=self.store)
        self._guard_cache = (now, status)
        return status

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

    # --- Low-level CCAM helpers ---

    def _run_ccam(self, args: list[str], timeout: int = 25) -> subprocess.CompletedProcess[str]:
        env = enriched_env()
        # Preserve loopback proxy when launched from systemd GUI where shell proxy env may be absent
        if not env.get("HTTPS_PROXY") and not env.get("https_proxy"):
            env["HTTP_PROXY"] = "http://127.0.0.1:17897"
            env["HTTPS_PROXY"] = "http://127.0.0.1:17897"
            env["http_proxy"] = "http://127.0.0.1:17897"
            env["https_proxy"] = "http://127.0.0.1:17897"
            env.setdefault("NO_PROXY", "localhost,127.0.0.1,::1")
            env.setdefault("no_proxy", env["NO_PROXY"])
        exe = shutil.which("ccam", path=env["PATH"])
        if not exe:
            raise AdapterError("未找到 ccam 命令，请确认 ~/.local/bin/ccam 已安装。")
        return subprocess.run(
            [exe, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
            check=False,
        )

    def _ccam_json(self, args: list[str], timeout: int = 25) -> Any:
        res = self._run_ccam(args, timeout=timeout)
        if res.returncode != 0:
            raise AdapterError(sanitize_text(res.stderr or res.stdout or "ccam 调用失败"))
        return json.loads(res.stdout or "[]")

    def _read_ccam_config(self) -> dict[str, Any]:
        if not CCAM_CONFIG_PATH.is_file():
            return {"default": None, "auto_strategy": "headroom", "auto_switch": True}
        try:
            data = tomllib.loads(CCAM_CONFIG_PATH.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError):
            return {"default": None, "auto_strategy": "headroom", "auto_switch": True}
        return {
            "default": data.get("default"),
            "auto_strategy": data.get("auto_strategy") or "headroom",
            "auto_switch": bool(data.get("auto_switch", True)),
        }

    def _write_ccam_config_key(self, key: str, value: str | bool) -> None:
        if not CCAM_CONFIG_PATH.is_file():
            raise AdapterError("未找到 ~/.config/ccam/config.toml")
        text = CCAM_CONFIG_PATH.read_text(encoding="utf-8")
        if key == "auto_strategy":
            valid = {s["id"] for s in CCAM_STRATEGIES}
            if value not in valid:
                raise AdapterError(f"不支持的 CCAM 策略：{value}")
            line = f"auto_strategy = '{value}'"
            text = _STRATEGY_RE.sub(line, text) if _STRATEGY_RE.search(text) else f"{line}\n{text}"
        elif key == "auto_switch":
            line = f"auto_switch = {'true' if value else 'false'}"
            text = _AUTO_SWITCH_RE.sub(line, text) if _AUTO_SWITCH_RE.search(text) else f"{line}\n{text}"
        else:
            raise AdapterError(f"不支持的 CCAM 配置项：{key}")
        tmp = CCAM_CONFIG_PATH.with_suffix(".toml.tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, CCAM_CONFIG_PATH)

    def _ccam_running_sessions(self, name: str) -> int:
        lock_dir = CCAM_LOCKS_DIR / f"profile-{name}"
        if not lock_dir.is_dir():
            return 0
        count = 0
        for marker in lock_dir.glob("[0-9]*"):
            try:
                started = Path(f"/proc/{marker.name}/stat").read_text().rsplit(")", 1)[1].split()[19]
                if started == marker.read_text().strip():
                    count += 1
            except (OSError, IndexError):
                continue
        return count

    def _read_statusline(self, name: str) -> dict[str, Any] | None:
        path = CCAM_USAGE_DIR / f"{name}.statusline.json"
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        measured = parse_iso_time(data.get("at"))
        limits = data.get("limits") or {}
        if measured is None or not limits:
            return None
        return {"at": measured, "limits": limits}

    def _live_weekly_file(self, name: str) -> dict[str, Any] | None:
        path = CCAM_USAGE_DIR / f"{name}.json"
        if not path.is_file():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))["limits"]["weekly"]
        except (OSError, ValueError, KeyError, TypeError):
            return None

    # --- Low-level CU (claude-unlimited) helpers ---

    def _cu_http(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        csrf: bool = False,
        timeout: float = 4.0,
    ) -> tuple[int, Any]:
        conn = http.client.HTTPConnection(CU_HOST, CU_PORT, timeout=timeout)
        headers = {"Host": f"{CU_HOST}:{CU_PORT}"}
        payload = b""
        if body is not None:
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if csrf:
            token = self._ensure_cu_csrf()
            if token:
                headers["X-CSRF-Token"] = token
        try:
            conn.request(method, path, body=payload if body is not None else None, headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
            parsed = json.loads(raw.decode("utf-8")) if raw else None
            return resp.status, parsed
        finally:
            conn.close()

    def _ensure_cu_csrf(self) -> str | None:
        with self._csrf_lock:
            if self._csrf_token:
                return self._csrf_token
        try:
            status, data = self._cu_http("GET", "/api/status", timeout=2.0)
            if status == 200 and isinstance(data, dict) and data.get("csrf_token"):
                with self._csrf_lock:
                    self._csrf_token = str(data["csrf_token"])
                return self._csrf_token
        except (OSError, json.JSONDecodeError, http.client.HTTPException):
            pass
        return None

    def _cu_systemd_status(self) -> dict[str, Any]:
        unit_file = Path.home() / ".config/systemd/user/claude-unlimited.service"
        installed = unit_file.is_file()
        running = False
        pid: int | None = None
        if shutil.which("systemctl"):
            res = subprocess.run(
                [
                    "systemctl",
                    "--user",
                    "show",
                    "claude-unlimited.service",
                    "--property=ActiveState,MainPID,LoadState",
                ],
                capture_output=True,
                text=True,
                timeout=4,
                check=False,
            )
            props = {}
            for line in res.stdout.splitlines():
                if "=" in line:
                    k, v = line.split("=", 1)
                    props[k.strip()] = v.strip()
            installed = installed or props.get("LoadState") == "loaded"
            running = props.get("ActiveState") == "active"
            try:
                p = int(props.get("MainPID") or "0")
                pid = p if p > 0 else None
            except ValueError:
                pid = None
        return {"installed": installed, "running": running, "pid": pid}

    def _read_cu_offline_config(self) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
        """Read ONLY non-secret public fields from ~/.claude-unlimited/config.json & runtime_state.json."""
        profiles: list[dict[str, Any]] = []
        settings: dict[str, Any] = {
            "distribute_sessions_default": False,
            "return_to_preferred": False,
            "keep_usage_fresh": True,
            "fable_limit_all_profiles": False,
        }
        runtime: dict[str, Any] = {}
        if CU_CONFIG_PATH.is_file():
            try:
                raw = json.loads(CU_CONFIG_PATH.read_text(encoding="utf-8"))
                for p in raw.get("profiles") or []:
                    profiles.append(
                        {
                            "id": p.get("id"),
                            "name": p.get("name"),
                            "kind": p.get("kind", "oauth"),
                            "plan": p.get("plan"),
                            "priority": p.get("priority", 1),
                            "switch_threshold": p.get("switch_threshold", 98.0),
                            "enabled": bool(p.get("enabled", True)),
                            "automatic": bool(p.get("automatic", False)),
                            "account_uuid": p.get("account_uuid"),
                            "forced_for_subagents": bool(p.get("forced_for_subagents", False)),
                            "leave_on_fable_limit": bool(p.get("leave_on_fable_limit", False)),
                        }
                    )
                s_raw = raw.get("settings") or {}
                for k in settings:
                    if k in s_raw:
                        settings[k] = bool(s_raw[k])
            except (OSError, json.JSONDecodeError):
                pass
        if CU_RUNTIME_PATH.is_file():
            try:
                rt = json.loads(CU_RUNTIME_PATH.read_text(encoding="utf-8"))
                if isinstance(rt, dict):
                    runtime = rt
            except (OSError, json.JSONDecodeError):
                pass
        return profiles, settings, runtime

    def _probe_cu(self) -> dict[str, Any]:
        svc = self._cu_systemd_status()
        online = False
        cu_status: dict[str, Any] = {}
        cu_profiles: list[dict[str, Any]] = []
        cu_settings: dict[str, Any] = {}
        cu_pins: list[dict[str, Any]] = []
        cu_proc: dict[str, Any] = {}
        version: str | None = None

        try:
            st, health = self._cu_http("GET", "/health", timeout=1.5)
            if st == 200 and isinstance(health, dict) and health.get("status") == "ok":
                online = True
                version = health.get("version")
                _, st_data = self._cu_http("GET", "/api/status", timeout=2.0)
                if isinstance(st_data, dict):
                    cu_status = st_data
                    if st_data.get("csrf_token"):
                        with self._csrf_lock:
                            self._csrf_token = str(st_data["csrf_token"])
                _, pr_data = self._cu_http("GET", "/api/profiles", timeout=2.5)
                if isinstance(pr_data, dict):
                    cu_profiles = pr_data.get("profiles") or []
                _, set_data = self._cu_http("GET", "/api/settings", timeout=2.0)
                if isinstance(set_data, dict):
                    cu_settings = set_data.get("settings") or {}
                _, pin_data = self._cu_http("GET", "/api/branch-pins", timeout=2.0)
                if isinstance(pin_data, dict):
                    cu_pins = pin_data.get("pins") or []
                _, proc_data = self._cu_http("GET", "/api/process", timeout=2.0)
                if isinstance(proc_data, dict):
                    cu_proc = proc_data
        except (OSError, json.JSONDecodeError, http.client.HTTPException):
            online = False

        if not online:
            offline_profiles, offline_settings, offline_rt = self._read_cu_offline_config()
            cu_settings = offline_settings
            rt_profiles = offline_rt.get("profiles") if isinstance(offline_rt.get("profiles"), dict) else {}
            for p in offline_profiles:
                rt = rt_profiles.get(p["id"]) or {}
                p["state"] = rt.get("state") or ("eligible" if p["enabled"] else "disabled")
                p["usage_5h_percent"] = rt.get("last_usage_percent")
                p["usage_5h_resets_at"] = rt.get("resets_at")
                p["usage_7d_percent"] = rt.get("last_usage_percent_7d")
                p["usage_7d_resets_at"] = rt.get("resets_at_7d")
                p["in_use_now"] = False
                p["live_agents"] = 0
                cu_profiles.append(p)
            # Also query latest usage timestamps from SQLite if present
            if CU_DB_PATH.is_file():
                try:
                    uri = CU_DB_PATH.as_uri() + "?mode=ro"
                    with sqlite3.connect(uri, uri=True, timeout=1.5) as db:
                        rows = db.execute(
                            "SELECT profile_id, MAX(ts) FROM usage_event GROUP BY profile_id"
                        ).fetchall()
                        latest_map = {str(r[0]): r[1] for r in rows if r[0]}
                        for p in cu_profiles:
                            if p["id"] in latest_map:
                                p["last_used_at"] = latest_map[p["id"]]
                except sqlite3.Error:
                    pass

        service = ServiceState(
            id="claude-unlimited",
            name="Claude 调度服务 (CU)",
            platform="claude",
            managed_by_hub=True,
            installed=bool(svc["installed"] or CU_VENV_PYTHON.is_file()),
            running=online,
            pid=cu_proc.get("pid") or svc["pid"] if online else None,
            endpoint=f"http://{CU_HOST}:{CU_PORT}",
            port=CU_PORT,
            uptime_seconds=cu_proc.get("uptime_seconds") or cu_status.get("uptime_seconds"),
            memory_mb=cu_proc.get("memory_mb"),
            version=version,
            detail="代理与自动轮换运行中" if online else "已停止（CCAM 账号与额度仍可查看与手动切换）",
            can_control=True,
        )

        return {
            "online": online,
            "service": service,
            "status": cu_status,
            "profiles": cu_profiles,
            "settings": cu_settings,
            "branch_pins": cu_pins,
        }

    def _run_cu_repo_helper(self, code: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Run a short, official claude_unlimited repository write when CU daemon is stopped."""
        if not CU_VENV_PYTHON.is_file():
            raise AdapterError("未找到 Claude Unlimited 运行环境")
        res = subprocess.run(
            [str(CU_VENV_PYTHON), "-c", code],
            input=json.dumps(payload, ensure_ascii=False),
            capture_output=True,
            text=True,
            timeout=10,
            env=enriched_env(),
            check=False,
        )
        if res.returncode != 0:
            raise AdapterError(sanitize_text(res.stderr or res.stdout or "更新 CU 配置失败"))
        return json.loads(res.stdout or '{"ok": true}')

    def _cu_patch_profile(self, cu_id: str, fields: dict[str, Any]) -> None:
        cu = self._probe_cu()
        if cu["online"]:
            st, data = self._cu_http("PATCH", f"/api/profiles/{cu_id}", fields, csrf=True)
            if st == 403:
                with self._csrf_lock:
                    self._csrf_token = None
                st, data = self._cu_http("PATCH", f"/api/profiles/{cu_id}", fields, csrf=True)
            if st >= 400:
                msg = data.get("message") if isinstance(data, dict) else f"HTTP {st}"
                raise AdapterError(f"更新 CU 账号失败：{sanitize_text(str(msg))}")
            return
        code = (
            "import json, sys; from claude_unlimited import profiles; "
            "p = json.loads(sys.stdin.read()); "
            "profiles.update_profile(p['id'], **p['fields']); "
            "print(json.dumps({'ok': True}))"
        )
        self._run_cu_repo_helper(code, {"id": cu_id, "fields": fields})

    def _cu_delete_profile(self, cu_id: str) -> None:
        cu = self._probe_cu()
        if cu["online"]:
            st, data = self._cu_http("DELETE", f"/api/profiles/{cu_id}", None, csrf=True)
            if st == 403:
                with self._csrf_lock:
                    self._csrf_token = None
                st, data = self._cu_http("DELETE", f"/api/profiles/{cu_id}", None, csrf=True)
            if st >= 400:
                msg = data.get("message") if isinstance(data, dict) else f"HTTP {st}"
                raise AdapterError(f"移除 CU 账号失败：{sanitize_text(str(msg))}")
            return
        code = (
            "import json, sys; from claude_unlimited import profiles; "
            "p = json.loads(sys.stdin.read()); "
            "profiles.delete_profile(p['id']); "
            "print(json.dumps({'ok': True}))"
        )
        self._run_cu_repo_helper(code, {"id": cu_id})

    # --- Unified Snapshot ---

    def get_snapshot(self, *, force_refresh: bool = False, mask_emails: bool = True) -> dict[str, Any]:
        notes = self.store.get_notes()
        ccam_cfg = self._read_ccam_config()
        cu = self._probe_cu()

        ccam_error: str | None = None
        listed: list[dict[str, Any]] = []
        usage_map: dict[str, dict[str, Any]] = {}
        picked_name: str | None = None
        picked_reason: str | None = None

        try:
            listed = self._ccam_json(["list", "--json"], timeout=15)
            now_epoch = time.time()
            reset_due = self._next_reset_ts is not None and now_epoch >= self._next_reset_ts
            bypass_cache = force_refresh or (now_epoch - self._last_live_usage_ts >= 120.0) or reset_due
            u_args = ["usage", "--json"]
            if bypass_cache:
                u_args.append("--no-cache")
            usage_list = self._ccam_json(u_args, timeout=25)
            if bypass_cache:
                self._last_live_usage_ts = time.time()
            usage_map = {str(item.get("name")): item for item in usage_list if isinstance(item, dict)}
            pick_res = self._run_ccam(["pick", "--dry-run", "--json"], timeout=10)
            if pick_res.returncode == 0 and pick_res.stdout.strip():
                p_obj = json.loads(pick_res.stdout)
                picked_name = p_obj.get("name")
                picked_reason = p_obj.get("reason")
        except Exception as exc:
            ccam_error = sanitize_text(str(exc))

        # Index CU profiles by email (name) and account_uuid; link each CU profile at most once,
        # preferring live CCAM accounts when multiple CCAM slots share an email.
        cu_by_email: dict[str, dict[str, Any]] = {}
        cu_by_uuid: dict[str, dict[str, Any]] = {}
        matched_cu_ids: set[str] = set()
        for cp in cu["profiles"]:
            if cp.get("kind") not in ("oauth", "api", None):
                continue
            cname = str(cp.get("name") or "").strip().lower()
            if cname:
                cu_by_email[cname] = cp
            if cp.get("account_uuid"):
                cu_by_uuid[str(cp["account_uuid"])] = cp

        # Pre-assign CU profiles so an active ("ok") or default CCAM slot ALWAYS wins over an expired duplicate email
        ccam_to_cu: dict[str, dict[str, Any]] = {}
        def _match_rank(m: dict[str, Any]) -> tuple[int, int]:
            u = usage_map.get(str(m.get("name") or "")) or {}
            st = str(u.get("status") or "unknown")
            err = str(u.get("error") or "").lower()
            if st == "ok":
                tier = 0
            elif m.get("default"):
                tier = 1
            elif st not in ("expired", "logged_out"):
                tier = 2
            elif st == "expired" and "access token expired" in err:
                tier = 3
            else:
                tier = 4
            return (tier, int(m.get("slot") or 999))

        ordered_for_match = sorted(listed, key=_match_rank)
        for meta in ordered_for_match:
            name = str(meta.get("name") or "")
            email = (meta.get("email") or "").strip().lower()
            cp = cu_by_email.get(email) if email else None
            if cp is not None and str(cp["id"]) not in matched_cu_ids:
                ccam_to_cu[name] = cp
                matched_cu_ids.add(str(cp["id"]))

        # Sample burn rates for CCAM profiles
        burn_rates = self._burn.sample([str(item.get("name")) for item in listed if item.get("name")])

        cu_current_id = cu["status"].get("current_profile_id")
        cu_live_agents = cu["status"].get("live_agents") or {}
        now_utc = datetime.now(timezone.utc)

        accounts: list[AccountRecord] = []
        alerts: list[AlertItem] = []

        for meta in sorted(listed, key=lambda x: x.get("slot") or 999):
            name = str(meta.get("name") or "")
            email = meta.get("email")
            u_item = dict(usage_map.get(name) or {})

            # Overlay live statusline only when usage didn't just come from a live API call and statusline is newer
            line = self._read_statusline(name)
            measured = parse_iso_time(u_item.get("at"))
            limits = dict(u_item.get("limits") or {})
            source = u_item.get("source") or "cache"
            if source != "live" and line and (measured is None or line["at"] > measured):
                for wk in ("five_hour", "weekly"):
                    inc = line["limits"].get(wk) or {}
                    if inc.get("known"):
                        limits[wk] = inc
                weekly_file = self._live_weekly_file(name)
                if weekly_file:
                    limits["weekly"] = weekly_file
                u_item["at"] = line["at"].isoformat()
                source = "statusline"

            cp = ccam_to_cu.get(name)

            raw_status = str(u_item.get("status") or "unknown")
            raw_error = str(u_item.get("error") or "")
            cu_state = str(cp.get("state") or "") if (cp and cu["online"]) else ""
            # When CCAM only reports an unrefreshed access token while the linked live CU profile
            # is actively healthy, surface CU's live state/usage instead of falsely marking expired.
            ccam_renewable_with_live_cu = bool(
                raw_status == "expired"
                and "access token expired" in raw_error.lower()
                and cu["online"]
                and cp is not None
                and cu_state in ("eligible", "draining", "exhausted", "cooldown")
            )
            effective_raw_status = "ok" if ccam_renewable_with_live_cu else raw_status

            five_raw = limits.get("five_hour") or {}
            week_raw = limits.get("weekly") or {}

            five_known = bool(five_raw.get("known")) and raw_status not in ("expired", "logged_out")
            week_known = bool(week_raw.get("known")) and raw_status not in ("expired", "logged_out")
            five_used = five_raw.get("percent") if five_known else None
            week_used = week_raw.get("percent") if week_known else None
            five_reset = five_raw.get("resets_at") if five_known else None
            week_reset = week_raw.get("resets_at") if week_known else None

            # Fallback to CU percentages ONLY when CU is live/online and window is not expired/stale
            if cu["online"] and effective_raw_status not in ("expired", "logged_out") and cp:
                if five_used is None and cp.get("usage_5h_percent") is not None:
                    r5 = parse_iso_time(cp.get("usage_5h_resets_at"))
                    if r5 is None or r5 > now_utc:
                        five_used = cp["usage_5h_percent"]
                        five_reset = cp.get("usage_5h_resets_at")
                        five_known = True
                if week_used is None and cp.get("usage_7d_percent") is not None:
                    r7 = parse_iso_time(cp.get("usage_7d_resets_at"))
                    if r7 is None or r7 > now_utc:
                        week_used = cp["usage_7d_percent"]
                        week_reset = cp.get("usage_7d_resets_at")
                        week_known = True

            five_win = _window_from_used(five_used, five_reset, known=five_known, minutes=300, label="5小时")
            week_win = _window_from_used(week_used, week_reset, known=week_known, minutes=10080, label="周额度")

            scoped_windows = []
            for sc in limits.get("scoped") or []:
                sw = _window_from_used(
                    sc.get("percent"),
                    sc.get("resets_at"),
                    known=bool(sc.get("known")),
                    label=str(sc.get("label") or sc.get("model") or "模型"),
                )
                scoped_windows.append(sw.to_dict())

            cu_enabled = bool(cp.get("enabled", True)) if cp else True
            cu_auto = bool(cp.get("automatic", False)) if cp else None
            cu_in_use = bool(cu["online"] and cp and (cp.get("in_use_now") or cp["id"] == cu_current_id))

            # Derive clear status & actionable reason
            status = "unknown"
            status_label = "状态未知"
            err_reason: str | None = None

            if cp and not cu_enabled:
                status = "disabled"
                status_label = "已停用"
                err_reason = "已在 CU 调度池中手动停用"
            elif effective_raw_status == "logged_out":
                status = "logged_out"
                status_label = "未登录"
                err_reason = "账号尚未登录，需点击「登录/重新授权」完成认证。"
            elif effective_raw_status == "expired" or (cu["online"] and cu_state == "auth_invalid"):
                status = "expired"
                status_label = "登录已过期"
                err_reason = sanitize_text(u_item.get("error") or "OAuth 登录态已过期，需重新授权登录。")
            elif (week_win.remaining_percent is not None and week_win.remaining_percent <= 0) or (
                five_win.remaining_percent is not None and five_win.remaining_percent <= 0
            ) or cu_state == "exhausted":
                status = "exhausted"
                status_label = "周额已满" if (week_win.remaining_percent is not None and week_win.remaining_percent <= 0) else "5h 额满"
                err_reason = "当前时间窗口额度已耗尽，等待窗口重置后自动恢复。"
            elif cu_state == "cooldown":
                status = "limited"
                status_label = "限流冷却中"
                err_reason = "触发上游速率限制，CU 正在指数退避冷却。"
            elif five_win.remaining_percent is not None and five_win.remaining_percent <= 15:
                status = "warning"
                status_label = "余量偏低"
            elif effective_raw_status == "ok" or cu_state in ("eligible", "draining"):
                status = "available"
                status_label = "可用"

            ccam_running = self._ccam_running_sessions(name)
            cu_agents = int(cu_live_agents.get(cp["id"], 0)) if cp else 0
            burn_tps = burn_rates.get(name, 0.0)
            eta_min = self._burn.note_quota(name, five_used) if (five_used is not None and effective_raw_status == "ok") else None
            if burn_tps < 1.0:
                eta_min = None

            last_used = to_iso(meta.get("last_used"))
            if cp and cp.get("last_used_at"):
                cp_dt = parse_iso_time(cp["last_used_at"])
                m_dt = parse_iso_time(last_used)
                if cp_dt and (m_dt is None or cp_dt > m_dt):
                    last_used = cp_dt.isoformat()

            plan = meta.get("plan") or (f"Claude {cp['plan'].capitalize()}" if cp and cp.get("plan") else None)
            cu_current_healthy = bool(
                cu["online"]
                and cu_current_id
                and cp
                and cp["id"] == cu_current_id
                and cu_state in ("eligible", "draining")
            )
            is_current = bool(meta.get("default") or cu_current_healthy)

            rec = AccountRecord(
                platform="claude",
                id=name,
                slot=meta.get("slot"),
                alias=name,
                name=name,
                note=notes.get(f"claude:{name}", ""),
                email=email,
                masked_email=mask_email(email),
                plan=plan,
                five_hour=five_win,
                weekly=week_win,
                scoped_windows=scoped_windows,
                credits_balance=None,
                credits_supported=False,
                status=status,
                status_label=status_label,
                error_reason=err_reason,
                is_current=is_current,
                in_scheduler=cu_auto,
                enabled=cu_enabled,
                paused=bool(cp and not cu_enabled),
                priority=cp.get("priority") if cp else None,
                active_sessions=ccam_running + cu_agents,
                burn_rate_tps=burn_tps if burn_tps >= 0.5 else None,
                eta_minutes=eta_min,
                last_used_at=last_used,
                updated_at=to_iso(u_item.get("at")),
                capabilities={
                    "reauth": True,
                    "edit_note": True,
                    "rename": True,
                    "refresh": True,
                    "set_current": True,
                    "toggle_scheduler": cp is not None,
                    "toggle_enabled": cp is not None,
                    "open_terminal": True,
                    "remove": True,
                },
                meta={
                    "shortcut": meta.get("shortcut"),
                    "org": meta.get("org"),
                    "ccam_default": bool(meta.get("default")),
                    "ccam_recommended": name == picked_name,
                    "ccam_source": source,
                    "cu_linked": cp is not None,
                    "cu_profile_id": cp["id"] if cp else None,
                    "cu_in_use": cu_in_use,
                    "cu_switch_threshold": cp.get("switch_threshold") if cp else None,
                    "cu_forced_for_subagents": bool(cp.get("forced_for_subagents")) if cp else False,
                    "ccam_sessions": ccam_running,
                    "cu_live_agents": cu_agents,
                },
            )
            accounts.append(rec)

            if status in ("expired", "limited"):
                alerts.append(
                    AlertItem(
                        id=f"claude-{name}-{status}",
                        platform="claude",
                        severity="error" if status == "expired" else "warn",
                        title=f"Claude 账号 {name} {status_label}",
                        detail=err_reason or "需要检查账号状态",
                        account_id=name,
                        account_name=name,
                        timestamp=rec.updated_at,
                        action_label="重新授权" if status == "expired" else "查看详情",
                        action_type="reauth" if status == "expired" else "open_account",
                    )
                )

        # Include any CU-only Claude profiles not registered in CCAM
        for cp in cu["profiles"]:
            if cp.get("kind") not in ("oauth", "api", None):
                continue
            if str(cp["id"]) in matched_cu_ids:
                continue
            cid = f"cu:{cp['id']}"
            five_win = _window_from_used(cp.get("usage_5h_percent"), cp.get("usage_5h_resets_at"), known=cp.get("usage_5h_percent") is not None, minutes=300, label="5小时")
            week_win = _window_from_used(cp.get("usage_7d_percent"), cp.get("usage_7d_resets_at"), known=cp.get("usage_7d_percent") is not None, minutes=10080, label="周额度")
            st = "disabled" if not cp.get("enabled", True) else ("available" if cp.get("state") in ("eligible", "draining") else "unknown")
            accounts.append(
                AccountRecord(
                    platform="claude",
                    id=cid,
                    slot=None,
                    alias=str(cp.get("name") or cp["id"]),
                    name=str(cp.get("name") or cp["id"]),
                    note=notes.get(f"claude:{cid}", ""),
                    email=cp.get("name") if "@" in str(cp.get("name") or "") else None,
                    masked_email=mask_email(cp.get("name")),
                    plan=f"Claude {cp['plan'].capitalize()}" if cp.get("plan") else str(cp.get("kind") or "OAuth"),
                    five_hour=five_win,
                    weekly=week_win,
                    credits_balance=None,
                    credits_supported=False,
                    status=st,
                    status_label="可用" if st == "available" else ("已停用" if st == "disabled" else "待观测"),
                    is_current=bool(cu["online"] and cp["id"] == cu_current_id),
                    in_scheduler=bool(cp.get("automatic", False)),
                    enabled=bool(cp.get("enabled", True)),
                    paused=not bool(cp.get("enabled", True)),
                    priority=cp.get("priority"),
                    active_sessions=int(cu_live_agents.get(cp["id"], 0)),
                    last_used_at=to_iso(cp.get("last_used_at")),
                    capabilities={
                        "reauth": True,
                        "edit_note": True,
                        "rename": False,
                        "refresh": False,
                        "set_current": cu["online"],
                        "toggle_scheduler": True,
                        "toggle_enabled": True,
                        "open_terminal": True,
                        "remove": True,
                    },
                    meta={"cu_linked": True, "cu_only": True, "cu_profile_id": cp["id"]},
                )
            )

        if ccam_error:
            alerts.insert(
                0,
                AlertItem(
                    id="claude-ccam-error",
                    platform="claude",
                    severity="error",
                    title="CCAM 数据读取异常",
                    detail=ccam_error,
                ),
            )
        if not cu["online"]:
            alerts.append(
                AlertItem(
                    id="claude-cu-stopped",
                    platform="claude",
                    severity="info",
                    title="Claude 调度服务 (CU) 当前未运行",
                    detail="本地代理 127.0.0.1:4317 未启动；可在总览或调度中心一键启动，CCAM 独立会话不受影响。",
                    action_label="启动 CU 服务",
                    action_type="start_service",
                )
            )

        cu_strategy = "distribute" if cu["settings"].get("distribute_sessions_default") else "sticky_priority"
        upcoming_resets: list[float] = []
        for a in accounts:
            if a.status in ("expired", "logged_out"):
                continue
            for win in (a.five_hour, a.weekly):
                if win and win.resets_at:
                    dt = parse_iso_time(win.resets_at)
                    if dt is not None and dt > now_utc:
                        upcoming_resets.append(dt.timestamp())
        self._next_reset_ts = min(upcoming_resets) if upcoming_resets else None
        available_count = sum(1 for a in accounts if a.status in ("available", "warning"))
        active_account_names = [a.name for a in accounts if a.active_sessions > 0 or a.meta.get("cu_in_use")]
        current_account = (
            next((a.name for a in accounts if a.meta.get("ccam_default")), None)
            or next((a.name for a in accounts if a.is_current and a.status in ("available", "warning")), None)
            or next((a.name for a in accounts if a.is_current), None)
        )
        last_call = max((a.last_used_at for a in accounts if a.last_used_at), default=None)

        guard_status = self._get_guard_status(live=False)

        scheduler = {
            "platform": "claude",
            "service": cu["service"].to_dict(),
            "current_strategy": cu_strategy,
            "strategies": CU_STRATEGIES,
            "secondary_label": "CCAM 终端选号策略",
            "secondary_strategy": ccam_cfg["auto_strategy"],
            "secondary_strategies": CCAM_STRATEGIES,
            "settings": {
                "distribute_sessions_default": bool(cu["settings"].get("distribute_sessions_default", False)),
                "return_to_preferred": bool(cu["settings"].get("return_to_preferred", False)),
                "keep_usage_fresh": bool(cu["settings"].get("keep_usage_fresh", True)),
                "ccam_auto_switch": bool(ccam_cfg["auto_switch"]),
                "ccam_recommended": picked_name,
                "ccam_recommended_reason": picked_reason,
                "claude_guard_enabled": bool(guard_status.get("enabled", True)),
            },
            "guard": guard_status,
            "current_account": current_account,
            "active_accounts": active_account_names,
            "concurrency": sum(a.active_sessions for a in accounts),
            "branch_pins": cu["branch_pins"][:24],
            "notes": [
                "CU 服务负责代理自动轮换与分支负载均衡；CCAM 负责终端账号隔离与快速切换。",
                "启动 Claude 终端前默认经过防封号守卫：校验代理/DNS/WebRTC 并隔离非必要遥测流量。",
                "Claude 操作完全独立，不会影响 GPT / Codex 账号池或固定出口。",
            ],
        }

        return {
            "platform": self.descriptor(),
            "accounts": [a.to_dict(mask_emails=mask_emails) for a in accounts],
            "services": [cu["service"].to_dict()],
            "scheduler": scheduler,
            "alerts": [al.to_dict() for al in alerts],
            "summary": {
                "total": len(accounts),
                "available": available_count,
                "in_scheduler": sum(1 for a in accounts if a.in_scheduler and a.enabled),
                "current_account": current_account,
                "recommended_account": picked_name,
                "active_sessions": sum(a.active_sessions for a in accounts),
                "last_used_at": last_call,
                "service_running": cu["online"],
            },
            "error": ccam_error,
        }

    # --- Actions ---

    def platform_action(self, action: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = payload or {}
        if action == "add_account":
            raise AdapterError("新账号须先登记唯一固定 IP，未绑定时禁止登录。")
        if action == "open_cu_dashboard":
            if not self._probe_cu()["online"]:
                raise AdapterError("CU 调度服务未运行，请先启动后再打开原生后台。")
            subprocess.Popen(
                ["xdg-open", f"http://{CU_HOST}:{CU_PORT}/"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return {"ok": True, "message": "已在浏览器打开 CU 本地面板。"}
        if action == "run_antiban_check":
            guard = self._get_guard_status(live=True)
            level = "error" if guard["status"] == "fail" else ("warn" if guard["status"] == "warn" else "info")
            self.store.record_audit("claude", f"防封号安全自检：{guard['summary']}", level=level)
            if guard["status"] == "fail":
                detail = "；".join(guard["critical_failures"][:3])
                return {"ok": True, "guard": guard, "message": f"防封自检发现风险：{detail}"}
            return {"ok": True, "guard": guard, "message": f"防封自检完成：{guard['summary']}。"}
        if action == "launch_cu_pool":
            if not self._probe_cu()["online"]:
                raise AdapterError("CU 调度服务 (127.0.0.1:4317) 未运行，请先启动后再开启并发调度终端。")
            argv = build_guarded_launch_argv(mode="cu-distribute")
            res = launch_in_terminal(argv, title="Claude CU · 并发负载均衡终端", hold_after=False)
            self.store.record_audit("claude", "启动 CU 并发调度终端（含防封守卫）")
            return {"ok": True, "message": "已按 CU 并发调度模式启动终端（含防封号守卫与遥测隔离）。", **res}
        return super().platform_action(action, payload)

    def account_action(
        self, account_id: str, action: str, payload: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        payload = payload or {}
        snap = self.get_snapshot(force_refresh=False, mask_emails=False)
        acc = next((a for a in snap["accounts"] if a["id"] == account_id), None)
        if acc is None:
            raise AdapterError(f"未找到 Claude 账号：{account_id}")
        cu_id = (acc.get("meta") or {}).get("cu_profile_id")
        is_cu_only = bool((acc.get("meta") or {}).get("cu_only"))

        if action in {"set_current", "enable", "resume", "join_scheduler", "reauth", "open_terminal"}:
            try:
                uid, _, _ = binding(account_id)
                if cu_id and binding("cu:" + str(cu_id))[0] != uid:
                    raise ValueError("身份不一致")
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                raise AdapterError("账号身份或固定 IP 绑定异常，操作已阻止。") from exc

        if action == "set_note":
            note = self.store.set_note("claude", account_id, str(payload.get("note") or ""))
            self.store.record_audit("claude", f"更新备注：{account_id}", account=account_id)
            return {"ok": True, "note": note, "message": "已保存账号备注。"}

        if action == "rename":
            if is_cu_only:
                raise AdapterError("该账号仅存在于 CU，不支持 CCAM 重命名。")
            new_name = str(payload.get("new_name") or "").strip()
            if not new_name or not re.fullmatch(r"[A-Za-z0-9._-]{1,40}", new_name):
                raise AdapterError("账号名称仅允许字母、数字、点、下划线和连字符。")
            res = self._run_ccam(["rename", account_id, new_name])
            if res.returncode != 0:
                raise AdapterError(sanitize_text(res.stderr or res.stdout or "重命名失败"))
            old_note = self.store.get_note("claude", account_id)
            if old_note:
                self.store.set_note("claude", new_name, old_note)
                self.store.set_note("claude", account_id, "")
            self.store.record_audit("claude", f"重命名账号：{account_id} → {new_name}", account=new_name)
            return {"ok": True, "message": f"已将 {account_id} 重命名为 {new_name}。"}

        if action == "refresh":
            if not is_cu_only:
                # Strictly read-only usage check (zero model quota consumed)
                self._ccam_json(["usage", "--json", "--no-cache"], timeout=25)
            self.store.record_audit("claude", f"刷新只读额度与状态：{account_id}", account=account_id)
            return {"ok": True, "message": f"已刷新 {account_id} 的实时状态。"}

        if action == "set_current":
            messages: list[str] = []
            if not is_cu_only:
                res = self._run_ccam(["use", account_id])
                if res.returncode != 0:
                    raise AdapterError(sanitize_text(res.stderr or res.stdout or "切换 CCAM 默认账号失败"))
                messages.append(f"CCAM 默认账号已设为 {account_id}")
            if cu_id:
                cu = self._probe_cu()
                if cu["online"]:
                    if not acc.get("enabled"):
                        raise AdapterError("该账号在 CU 中已停用，请先启用后再设为 CU 当前账号。")
                    st, data = self._cu_http("POST", f"/api/profiles/{cu_id}/take-over", {}, csrf=True)
                    if st == 403:
                        with self._csrf_lock:
                            self._csrf_token = None
                        st, data = self._cu_http("POST", f"/api/profiles/{cu_id}/take-over", {}, csrf=True)
                    if st >= 400:
                        msg = data.get("message") if isinstance(data, dict) else f"HTTP {st}"
                        raise AdapterError(f"CU 接管当前账号失败：{sanitize_text(str(msg))}")
                    messages.append("CU 调度主号已接管")
            self.store.record_audit("claude", f"设为当前账号：{account_id}", detail="；".join(messages), account=account_id)
            return {"ok": True, "message": "；".join(messages) or "已设为当前账号。"}

        if action in ("join_scheduler", "leave_scheduler"):
            if not cu_id:
                raise AdapterError(f"{account_id} 尚未接入 CU 调度池，请先通过「添加账号 (CU)」完成绑定。")
            auto = action == "join_scheduler"
            self._cu_patch_profile(cu_id, {"automatic": auto})
            verb = "加入" if auto else "退出"
            self.store.record_audit("claude", f"账号 {account_id} 已{verb}自动调度", account=account_id)
            return {"ok": True, "message": f"已将 {account_id} {verb} CU 自动调度池。"}

        if action in ("enable", "disable", "pause", "resume"):
            if not cu_id:
                raise AdapterError(f"{account_id} 尚未接入 CU 调度池，暂不支持独立启停。")
            enable = action in ("enable", "resume")
            self._cu_patch_profile(cu_id, {"enabled": enable})
            verb = "启用" if enable else "停用"
            self.store.record_audit("claude", f"账号 {account_id} 已{verb}", account=account_id)
            return {"ok": True, "message": f"已{verb} Claude 账号 {account_id}。"}

        if action == "set_priority":
            if not cu_id:
                raise AdapterError(f"{account_id} 尚未接入 CU 调度池。")
            prio = int(payload.get("priority", 1))
            if prio < 1 or prio > 99:
                raise AdapterError("优先级需在 1–99 之间。")
            self._cu_patch_profile(cu_id, {"priority": prio})
            self.store.record_audit("claude", f"调整 {account_id} 优先级为 #{prio}", account=account_id)
            return {"ok": True, "message": f"已将 {account_id} 调度优先级设为 #{prio}。"}

        if action == "reauth":
            if is_cu_only or payload.get("target") == "cu":
                if not cu_id:
                    raise AdapterError("没有关联的 CU 身份，已阻止授权。")
                res = launch_in_terminal(["cu", "reauth", "--profile-id", str(cu_id)], title=f"Claude · CU 重新授权 ({account_id})")
                self.store.record_audit("claude", f"启动 CU 重新授权：{account_id}", account=account_id)
                return {"ok": True, "message": "已打开终端执行 CU 重新授权。", **res}
            res = launch_in_terminal(["ccam", "login", account_id], title=f"Claude · CCAM 重新登录 ({account_id})")
            self.store.record_audit("claude", f"启动 CCAM 重新登录：{account_id}", account=account_id)
            return {"ok": True, "message": f"已打开终端为 {account_id} 执行官方登录。", **res}

        if action == "open_terminal":
            if is_cu_only and cu_id:
                argv = build_guarded_launch_argv(mode="cu-profile", account=acc["name"])
                res = launch_in_terminal(argv, title=f"Claude CU · {acc['name']}", hold_after=False)
                self.store.record_audit("claude", f"打开 CU 终端会话（防封守卫）：{acc['name']}", account=acc["name"])
                return {"ok": True, "message": f"已启动 CU 会话终端 ({acc['name']}，含防封守卫)。", **res}
            shortcut = (acc.get("meta") or {}).get("shortcut")
            prog = shutil.which(shortcut, path=enriched_env()["PATH"]) if shortcut else None
            if prog:
                argv = build_guarded_launch_argv(mode="shortcut", account=account_id, program=prog)
            else:
                argv = build_guarded_launch_argv(mode="ccam", account=account_id)
            res = launch_in_terminal(argv, title=f"Claude · {account_id}", hold_after=False)
            self.store.record_audit("claude", f"打开终端会话（防封守卫）：{account_id}", account=account_id)
            return {"ok": True, "message": f"已打开 {account_id} 的 Claude 终端（含防封号守卫）。", **res}

        if action == "remove":
            if not is_cu_only:
                res = self._run_ccam(["remove", "--yes", account_id])
                if res.returncode != 0:
                    # Fallback without --yes if version uses -y or fails
                    res = self._run_ccam(["remove", account_id])
                if res.returncode != 0:
                    raise AdapterError(sanitize_text(res.stderr or res.stdout or "移除 CCAM 账号失败"))
            if cu_id and (is_cu_only or payload.get("also_remove_cu")):
                self._cu_delete_profile(cu_id)
            self.store.set_note("claude", account_id, "")
            self.store.record_audit("claude", f"移除账号：{account_id}", level="warn", account=account_id)
            return {"ok": True, "message": f"已移除 Claude 账号 {account_id}。"}

        return super().account_action(account_id, action, payload)

    def scheduler_action(self, action: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = payload or {}
        if action == "set_strategy":
            strategy = str(payload.get("strategy") or "")
            group = str(payload.get("group") or "cu")
            if group == "ccam":
                self._write_ccam_config_key("auto_strategy", strategy)
                self.store.record_audit("claude", f"切换 CCAM 选号策略为 {strategy}")
                return {"ok": True, "message": f"CCAM 选号策略已切换为 {strategy}。"}
            if strategy not in ("sticky_priority", "distribute"):
                raise AdapterError(f"不支持的 CU 调度策略：{strategy}")
            distribute = strategy == "distribute"
            self._update_cu_settings({"distribute_sessions_default": distribute})
            label = "多分支负载均衡" if distribute else "优先级粘性轮换"
            self.store.record_audit("claude", f"切换 CU 调度策略为「{label}」")
            return {"ok": True, "message": f"CU 调度策略已切换为「{label}」。"}

        if action == "update_settings":
            cu_patch: dict[str, Any] = {}
            for key in ("return_to_preferred", "keep_usage_fresh", "fable_limit_all_profiles"):
                if key in payload:
                    cu_patch[key] = bool(payload[key])
            if cu_patch:
                self._update_cu_settings(cu_patch)
            if "ccam_auto_switch" in payload:
                self._write_ccam_config_key("auto_switch", bool(payload["ccam_auto_switch"]))
            if "claude_guard_enabled" in payload:
                self.store.update_settings({"claude_guard_enabled": bool(payload["claude_guard_enabled"])})
                self._guard_cache = None
            audit_payload = {
                **cu_patch,
                **({"ccam_auto_switch": payload["ccam_auto_switch"]} if "ccam_auto_switch" in payload else {}),
                **({"claude_guard_enabled": payload["claude_guard_enabled"]} if "claude_guard_enabled" in payload else {}),
            }
            self.store.record_audit("claude", "更新 Claude 调度参数", detail=json.dumps(audit_payload))
            return {"ok": True, "message": "已保存 Claude 调度与防封守卫设置。"}

        return super().scheduler_action(action, payload)

    def _update_cu_settings(self, changes: dict[str, Any]) -> None:
        cu = self._probe_cu()
        if cu["online"]:
            st, data = self._cu_http("PATCH", "/api/settings", changes, csrf=True)
            if st == 403:
                with self._csrf_lock:
                    self._csrf_token = None
                st, data = self._cu_http("PATCH", "/api/settings", changes, csrf=True)
            if st >= 400:
                msg = data.get("message") if isinstance(data, dict) else f"HTTP {st}"
                raise AdapterError(f"保存 CU 设置失败：{sanitize_text(str(msg))}")
            return
        code = (
            "import json, sys; from claude_unlimited.config import update_settings; "
            "c = json.loads(sys.stdin.read()); "
            "update_settings(**c); print(json.dumps({'ok': True}))"
        )
        self._run_cu_repo_helper(code, changes)

    def service_action(self, action: str) -> dict[str, Any]:
        cu_bin = shutil.which("cu", path=enriched_env()["PATH"])
        if not cu_bin:
            raise AdapterError("未找到 cu 命令，请确认 Claude Unlimited 已安装。")

        if action == "start":
            res = subprocess.run([cu_bin, "service-start"], capture_output=True, text=True, timeout=20, env=enriched_env(), check=False)
            if res.returncode != 0:
                raise AdapterError(sanitize_text(res.stderr or res.stdout or "启动 CU 服务失败"))
            # Wait briefly for HTTP health read-back
            for _ in range(25):
                if self._probe_cu()["online"]:
                    break
                time.sleep(0.2)
            state = self._probe_cu()
            if not state["online"]:
                raise AdapterError("CU 服务命令已执行，但 127.0.0.1:4317 尚未就绪，请检查日志。")
            self.store.record_audit("claude", "已启动 Claude 调度服务 (CU)", detail=f"PID {state['service'].pid}")
            return {"ok": True, "running": True, "message": "Claude 调度服务 (CU) 已启动。"}

        if action == "stop":
            res = subprocess.run([cu_bin, "service-stop"], capture_output=True, text=True, timeout=20, env=enriched_env(), check=False)
            # If daemon was started detached (`cu start` / `cu code`) instead of via systemd,
            # cleanly ask its own loopback /api/process/kill endpoint to stop it.
            if self._probe_cu()["online"]:
                try:
                    st, _ = self._cu_http("POST", "/api/process/kill", {}, csrf=True, timeout=5.0)
                    if st == 403:
                        with self._csrf_lock:
                            self._csrf_token = None
                        self._cu_http("POST", "/api/process/kill", {}, csrf=True, timeout=5.0)
                except (OSError, json.JSONDecodeError, http.client.HTTPException):
                    if res.returncode != 0:
                        raise AdapterError(sanitize_text(res.stderr or res.stdout or "停止 CU 服务失败"))
            for _ in range(25):
                if not self._probe_cu()["online"]:
                    break
                time.sleep(0.2)
            with self._csrf_lock:
                self._csrf_token = None
            self.store.record_audit("claude", "已停止 Claude 调度服务 (CU)", level="warn")
            return {"ok": True, "running": False, "message": "Claude 调度服务 (CU) 已停止。"}

        if action == "restart":
            if self._probe_cu()["online"]:
                res = subprocess.run([cu_bin, "restart"], capture_output=True, text=True, timeout=25, env=enriched_env(), check=False)
            else:
                res = subprocess.run([cu_bin, "service-start"], capture_output=True, text=True, timeout=20, env=enriched_env(), check=False)
            if res.returncode != 0:
                raise AdapterError(sanitize_text(res.stderr or res.stdout or "重启 CU 服务失败"))
            with self._csrf_lock:
                self._csrf_token = None
            for _ in range(30):
                if self._probe_cu()["online"]:
                    break
                time.sleep(0.2)
            state = self._probe_cu()
            self.store.record_audit("claude", "已重启 Claude 调度服务 (CU)", detail=f"PID {state['service'].pid}")
            return {"ok": True, "running": state["online"], "message": "Claude 调度服务 (CU) 已重启。"}

        return super().service_action(action)

    def get_logs(self, limit: int = 80) -> list[LogEntry]:
        entries: list[LogEntry] = []
        cu = self._probe_cu()
        events: list[dict[str, Any]] = []
        if cu["online"]:
            try:
                st, data = self._cu_http("GET", f"/api/activity?limit={min(limit, 200)}", timeout=2.5)
                if st == 200 and isinstance(data, dict):
                    events = data.get("events") or []
            except (OSError, json.JSONDecodeError, http.client.HTTPException):
                events = []
        elif CU_DB_PATH.is_file():
            try:
                uri = CU_DB_PATH.as_uri() + "?mode=ro"
                with sqlite3.connect(uri, uri=True, timeout=1.5) as db:
                    rows = db.execute(
                        "SELECT ts, category, text, meta FROM activity_event ORDER BY id DESC LIMIT ?",
                        (min(limit, 200),),
                    ).fetchall()
                    events = [
                        {"timestamp": r[0], "category": r[1], "text": r[2], "meta": r[3]}
                        for r in rows
                    ]
            except sqlite3.Error:
                events = []

        for ev in events:
            cat = str(ev.get("category") or "info").lower()
            level = "error" if cat == "error" else ("warn" if cat in ("rotation", "quota", "cooldown") else "info")
            summary_text = sanitize_text(ev.get("text") or ev.get("message") or cat or "CU 活动事件")
            entries.append(
                LogEntry(
                    timestamp=to_iso(ev.get("timestamp") or ev.get("ts")) or datetime.now(timezone.utc).isoformat(),
                    platform="claude",
                    source="cu-activity",
                    level=level,
                    message=summary_text,
                    detail=sanitize_text(ev.get("meta") or ""),
                )
            )
        return entries[:limit]

    def run_diagnostics(self) -> dict[str, Any]:
        lines: list[str] = []
        ok = True
        try:
            res = self._run_ccam(["doctor"], timeout=15)
            lines.extend([sanitize_text(l, 220) for l in (res.stdout or res.stderr).splitlines() if l.strip()])
            if res.returncode != 0:
                ok = False
        except Exception as exc:
            ok = False
            lines.append(f"CCAM 诊断异常：{sanitize_text(str(exc))}")

        cu_bin = shutil.which("cu", path=enriched_env()["PATH"])
        if cu_bin:
            res2 = subprocess.run([cu_bin, "doctor"], capture_output=True, text=True, timeout=15, env=enriched_env(), check=False)
            lines.append("--- Claude Unlimited ---")
            lines.extend([sanitize_text(l, 220) for l in (res2.stdout or res2.stderr).splitlines() if l.strip()])
        return {
            "platform": "claude",
            "ok": ok,
            "summary": "CCAM 与 CU 本地检查完成" if ok else "发现需关注的项",
            "lines": lines[:60],
        }
