"""Independent loopback-only concurrent multi-account scheduler for Antigravity (`agu` / `agud`).

Architecture parallels Claude Unlimited (`cu`, :4317) and GCAM Codex-LB (`gu`/`gud`, :24553):
- Runs strictly on 127.0.0.1:4319, completely isolated from Claude and GPT services.
- Tracks live active sessions (PIDs & concurrency per account), last_used_at, and cooldowns.
- Supports 5 real strategies:
    0. session_sticky     : (default) each new session goes to the seat with the fewest live leases,
                            then highest remaining quota, then slot order; seats under 10% remaining are never picked
    1. concurrent_balance : spread concurrent terminals/agents evenly (like CU distribute / gud)
    2. sticky_priority    : stay on top-priority healthy seat until low quota, then failover
    3. weekly_headroom    : pick highest remaining weekly quota seat
    4. manual_current     : pin to manually selected current account
- Model-aware routing: automatically filters out Hydrogen-only team seats when caller explicitly
  requests Neon, Carbon, Orchestrator, or Claude models.
- Zero model quota consumption by the scheduler itself; uses official `agy` CLI isolated profiles.
"""

from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import threading
import time
from typing import Any

from .models import sanitize_text
from .store import HubStore

AGY_SCHED_HOST = "127.0.0.1"
AGY_SCHED_PORT = 4319
ALLOWED_HOSTS = {"127.0.0.1", "localhost"}
VALID_STRATEGIES = ("session_sticky", "concurrent_balance", "sticky_priority", "weekly_headroom", "manual_current")
DEFAULT_STRATEGY = "session_sticky"
COOLDOWN_SECONDS = 300.0
EX_UNAVAILABLE = 69
EX_TEMPFAIL = 75
STICKY_MIN_REMAINING = 10.0

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PROFILE_RUNNER = PROJECT_ROOT / "scripts/agy-profile.sh"
DESKTOP_APP_RUNNER = PROJECT_ROOT / "scripts/agy-app.sh"


AGY_DISPATCHER = Path.home() / ".local/bin/agy"


def agy_dispatcher_replaced(path: Path | None = None) -> bool:
    """True when ~/.local/bin/agy is an ELF binary instead of the hub dispatcher script (e.g. auto-update)."""
    try:
        with open(path or AGY_DISPATCHER, "rb") as fh:
            return fh.read(4) == b"\x7fELF"
    except OSError:
        return False


def _pid_alive(pid: int | None) -> bool:
    if not pid or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _read_rss_mb(pid: int) -> float | None:
    try:
        for line in Path(f"/proc/{pid}/status").read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("VmRSS:"):
                kb = int(line.split()[1])
                return round(kb / 1024.0, 1)
    except Exception:
        return None
    return None


def model_supported_by_account(model: str | None, acc: dict[str, Any]) -> bool:
    """Check whether an account's tier/models can serve an explicitly requested model."""
    if not model:
        return True
    m = model.strip().lower()
    if not m:
        return True
    # Hydrogen is available on both personal & Gemini Team Standard trial seats
    if "hydrogen" in m:
        return True
    # Check models_desc reported by `agy usage --json` if available
    models_desc = str(((acc.get("meta") or {}).get("models_desc")) or acc.get("models_desc") or "").lower()
    if models_desc:
        if "neon" in m and "neon" in models_desc:
            return True
        if "carbon" in m and "carbon" in models_desc:
            return True
        if "orchestrator" in m and "orchestrator" in models_desc:
            return True
        if ("claude" in m or "gpt" in m) and (acc.get("scoped_windows") or acc.get("mode") == "default"):
            return True
        # Explicitly Hydrogen-only description cannot serve Neon/Carbon/Claude/Orchestrator
        if "hydrogen" in models_desc and "neon" not in models_desc:
            return False
    # Fallback based on plan/mode when models_desc hasn't been synced yet
    plan = str(acc.get("plan") or "").lower()
    mode = str(((acc.get("meta") or {}).get("mode")) or acc.get("mode") or "")
    if mode == "default" or "personal" in plan:
        return True
    # Team Standard trial currently only unlocks Hydrogen
    return False


class AgySchedulerEngine:
    """Thread-safe lease & strategy engine for concurrent Antigravity sessions."""

    def __init__(self, store: HubStore | None = None) -> None:
        self.store = store or HubStore()
        self._registry_path = self.store.data_dir / "antigravity_profiles.json"
        self._lock = threading.Lock()
        self.started_at = time.time()
        self._rr_cursor = 0
        self._leases: dict[str, dict[str, Any]] = {}
        self._last_used: dict[str, str] = {}
        self._cooldowns: dict[str, float] = {}
        self._accounts_cache: dict[str, dict[str, Any]] = {}
        self._events: deque[dict[str, Any]] = deque(maxlen=120)
        self._record_event("info", "Antigravity 并发调度引擎已启动", detail=f"监听 {AGY_SCHED_HOST}:{AGY_SCHED_PORT}")

    def _record_event(self, level: str, message: str, detail: str = "", account: str | None = None) -> None:
        self._events.appendleft(
            {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "platform": "antigravity",
                "source": "agy-scheduler",
                "level": level,
                "message": sanitize_text(message, 200),
                "detail": sanitize_text(detail, 260),
                "account": account,
            }
        )

    def _load_registry(self) -> dict[str, Any]:
        if self._registry_path.is_file():
            try:
                data = json.loads(self._registry_path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("profiles"), list):
                    return data
            except (OSError, json.JSONDecodeError):
                pass
        return {"current_id": "personal", "strategy": DEFAULT_STRATEGY, "profiles": []}

    def _save_strategy(self, strategy: str) -> None:
        reg = self._load_registry()
        reg["strategy"] = strategy
        self.store.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = self._registry_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(reg, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        tmp.replace(self._registry_path)

    def _prune_leases_locked(self) -> None:
        now = time.time()
        dead = []
        for lid, lease in self._leases.items():
            pid = lease.get("pid")
            if pid and not _pid_alive(int(pid)):
                dead.append(lid)
            elif not pid and (now - float(lease.get("created_ts") or now)) > 14400:
                dead.append(lid)
        for lid in dead:
            info = self._leases.pop(lid, None)
            if info:
                self._record_event("info", f"回收已结束会话 {info.get('account_name')}", account=info.get("account_name"))
        # Prune expired cooldowns
        for aid in [k for k, until in self._cooldowns.items() if until <= now]:
            self._cooldowns.pop(aid, None)

    def sync_accounts(self, accounts: list[dict[str, Any]]) -> None:
        with self._lock:
            self._accounts_cache = {str(a["id"]): a for a in accounts if isinstance(a, dict) and a.get("id")}

    def _build_candidates_locked(self) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        reg = self._load_registry()
        profiles = reg.get("profiles") or []
        merged: list[dict[str, Any]] = []
        for p in profiles:
            pid = str(p["id"])
            cached = self._accounts_cache.get(pid) or {}
            # Check token presence on disk if cache hasn't been populated yet
            if cached:
                status = str(cached.get("status") or "unknown")
                weekly_rem = (cached.get("weekly") or {}).get("remaining_percent")
                five_rem = (cached.get("five_hour") or {}).get("remaining_percent")
                models_desc = ((cached.get("meta") or {}).get("models_desc")) or None
                scoped_windows = cached.get("scoped_windows") or []
            else:
                mode = p.get("mode")
                home_dir = p.get("home_dir")
                if mode == "default":
                    has_tok = True
                elif home_dir:
                    base = Path(home_dir) / ".gemini"
                    has_tok = (
                        (base / "antigravity-cli" / "antigravity-oauth-token-unified").is_file()
                        or (base / "antigravity-unified-session").is_file()
                    )
                else:
                    has_tok = False
                status = "available" if has_tok else "logged_out"
                weekly_rem = None
                five_rem = None
                models_desc = None
                scoped_windows = []

            merged.append(
                {
                    "id": pid,
                    "slot": int(p.get("slot") or 999),
                    "name": str(p.get("name") or pid),
                    "email": str(cached.get("email") or p.get("email") or ""),
                    "plan": str(p.get("plan") or ""),
                    "mode": str(p.get("mode") or "isolated"),
                    "home_dir": p.get("home_dir"),
                    "enabled": bool(p.get("enabled", True)),
                    "in_scheduler": bool(p.get("in_scheduler", True)),
                    "status": status,
                    "weekly_remaining": float(weekly_rem) if weekly_rem is not None else None,
                    "five_remaining": float(five_rem) if five_rem is not None else None,
                    "models_desc": models_desc,
                    "scoped_windows": scoped_windows,
                }
            )
        return reg, merged

    def _active_counts_locked(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for lease in self._leases.values():
            aid = str(lease["account_id"])
            counts[aid] = counts.get(aid, 0) + 1
        return counts

    def _select_candidate_locked(
        self,
        *,
        strategy: str | None = None,
        model: str | None = None,
        account_id: str | None = None,
        advance_rr: bool = True,
    ) -> dict[str, Any]:
        reg, all_cands = self._build_candidates_locked()
        eff_strategy = strategy if strategy in VALID_STRATEGIES else str(reg.get("strategy") or DEFAULT_STRATEGY)
        if eff_strategy not in VALID_STRATEGIES:
            eff_strategy = DEFAULT_STRATEGY
        now = time.time()
        counts = self._active_counts_locked()
        candidates: int | None = None

        if account_id:
            picked = next((c for c in all_cands if c["id"] == account_id), None)
            if not picked:
                return {"ok": False, "error": f"未找到指定的 Antigravity 账号：{account_id}"}
            reason = "手动指定账号"
        elif eff_strategy == "manual_current":
            cur_id = str(reg.get("current_id") or "personal")
            picked = next((c for c in all_cands if c["id"] == cur_id), None)
            if not picked:
                return {"ok": False, "error": "当前未设置可用的 Antigravity 账号"}
            if picked["status"] not in ("available", "warning"):
                return {"ok": False, "error": f"当前账号 {picked['name']} 不可用（{picked['status']}），且固定单号模式禁止自动换号"}
            reason = "固定单号模式"
        else:
            eligible = [
                c
                for c in all_cands
                if c["enabled"]
                and c["in_scheduler"]
                and c["status"] in ("available", "warning")
                and self._cooldowns.get(c["id"], 0.0) <= now
                and model_supported_by_account(model, c)
            ]
            if not eligible:
                if model:
                    return {
                        "ok": False,
                        "error": f"没有支持模型 {model} 的可用 Antigravity 账号（企业试用席位当前仅支持 Hydrogen）",
                    }
                return {"ok": False, "error": "当前没有已登录且可用的 Antigravity 账号参与调度"}

            if eff_strategy == "session_sticky":
                pool = [
                    c
                    for c in eligible
                    if (c["weekly_remaining"] is None or c["weekly_remaining"] >= STICKY_MIN_REMAINING)
                    and (c["five_remaining"] is None or c["five_remaining"] >= STICKY_MIN_REMAINING)
                ]
                if not pool:
                    return {"ok": False, "error": "可用 Antigravity 席位剩余额度都低于 10%，暂不分配新会话"}
                pool.sort(
                    key=lambda c: (
                        counts.get(c["id"], 0),
                        -(c["weekly_remaining"] if c["weekly_remaining"] is not None else 50.0),
                        -(c["five_remaining"] if c["five_remaining"] is not None else 50.0),
                        c["slot"],
                    )
                )
                picked = pool[0]
                candidates = len(pool)
                wk_txt = f"，周剩 {picked['weekly_remaining']:.0f}%" if picked["weekly_remaining"] is not None else ""
                reason = f"会话粘性（在用会话 {counts.get(picked['id'], 0)}{wk_txt}，可用席位 {candidates}）"
            elif eff_strategy == "concurrent_balance":
                n = len(eligible)
                cursor = self._rr_cursor % n
                ordered = sorted(
                    enumerate(eligible),
                    key=lambda pair: (
                        counts.get(pair[1]["id"], 0),
                        -(pair[1]["weekly_remaining"] if pair[1]["weekly_remaining"] is not None else 80.0),
                        (pair[0] - cursor) % n,
                    ),
                )
                idx_chosen, picked = ordered[0]
                if advance_rr:
                    self._rr_cursor = (idx_chosen + 1) % n
                reason = f"并发负载均衡（当前并发 {counts.get(picked['id'], 0)}）"
            elif eff_strategy == "weekly_headroom":
                eligible.sort(
                    key=lambda c: (
                        -(c["weekly_remaining"] if c["weekly_remaining"] is not None else 80.0),
                        counts.get(c["id"], 0),
                        c["slot"],
                    )
                )
                picked = eligible[0]
                wk_txt = f"{picked['weekly_remaining']:.0f}%" if picked["weekly_remaining"] is not None else "未知"
                reason = f"周剩余额度优先（周剩 {wk_txt}）"
            else:  # sticky_priority
                cur_id = str(reg.get("current_id") or "")
                above_thresh = [
                    c
                    for c in eligible
                    if (c["weekly_remaining"] is None or c["weekly_remaining"] >= STICKY_MIN_REMAINING)
                    and (c["five_remaining"] is None or c["five_remaining"] >= STICKY_MIN_REMAINING)
                ]
                pool = above_thresh or eligible
                pool.sort(
                    key=lambda c: (
                        0 if c["id"] == cur_id else 1,
                        -(c["weekly_remaining"] if c["weekly_remaining"] is not None else 50.0),
                        c["slot"],
                    )
                )
                picked = pool[0]
                reason = "优先级粘性轮换"

        return {
            "ok": True,
            "picked": picked,
            "strategy": eff_strategy,
            "reason": reason,
            "candidates": candidates,
        }

    def pick_seat(
        self,
        *,
        strategy: str | None = None,
        model: str | None = None,
        account_id: str | None = None,
    ) -> dict[str, Any]:
        """Select the best Antigravity seat without holding a CLI lease (for Desktop APP launch / inspection)."""
        with self._lock:
            self._prune_leases_locked()
            sel = self._select_candidate_locked(
                strategy=strategy,
                model=model,
                account_id=account_id,
                advance_rr=False,
            )
            if not sel.get("ok"):
                return sel
            picked = sel["picked"]
            return {
                "ok": True,
                "strategy": sel["strategy"],
                "reason": sel["reason"],
                "candidates": sel["candidates"],
                "account": {
                    "id": picked["id"],
                    "name": picked["name"],
                    "email": picked["email"],
                    "mode": picked["mode"],
                    "home_dir": picked["home_dir"],
                    "weekly_remaining": picked["weekly_remaining"],
                    "five_remaining": picked["five_remaining"],
                },
            }

    def lease(
        self,
        *,
        strategy: str | None = None,
        model: str | None = None,
        pid: int | None = None,
        cwd: str | None = None,
        branch: str | None = None,
        account_id: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            self._prune_leases_locked()
            sel = self._select_candidate_locked(
                strategy=strategy,
                model=model,
                account_id=account_id,
                advance_rr=True,
            )
            if not sel.get("ok"):
                return sel
            picked = sel["picked"]
            eff_strategy = sel["strategy"]
            reason = sel["reason"]
            candidates = sel["candidates"]
            now = time.time()

            lease_id = secrets.token_hex(8)
            now_iso = datetime.now(timezone.utc).isoformat()
            lease_obj = {
                "lease_id": lease_id,
                "account_id": picked["id"],
                "account_name": picked["name"],
                "email": picked["email"],
                "pid": pid,
                "model": model,
                "cwd": cwd,
                "branch": branch or (Path(cwd).name if cwd else "cli"),
                "strategy": eff_strategy,
                "reason": reason,
                "started_at": now_iso,
                "created_ts": now,
            }
            self._leases[lease_id] = lease_obj
            self._last_used[picked["id"]] = now_iso
            new_conc = sum(1 for x in self._leases.values() if x["account_id"] == picked["id"])
            self._record_event(
                "info",
                f"调度分配 {picked['name']}（{reason}）",
                detail=f"策略={eff_strategy}，并发={new_conc}{f'，模型={model}' if model else ''}",
                account=picked["name"],
            )
            return {
                "ok": True,
                "lease_id": lease_id,
                "strategy": eff_strategy,
                "reason": reason,
                "concurrency": new_conc,
                "candidates": candidates,
                "account": {
                    "id": picked["id"],
                    "name": picked["name"],
                    "email": picked["email"],
                    "mode": picked["mode"],
                    "home_dir": picked["home_dir"],
                },
            }

    def release(self, lease_id: str, *, rate_limited: bool = False) -> dict[str, Any]:
        with self._lock:
            self._prune_leases_locked()
            info = self._leases.pop(lease_id, None)
            if not info:
                return {"ok": True, "released": False}
            if rate_limited:
                self._cooldowns[info["account_id"]] = time.time() + COOLDOWN_SECONDS
                self._record_event(
                    "warn",
                    f"{info['account_name']} 触发限流，进入 {int(COOLDOWN_SECONDS)}s 冷却",
                    account=info["account_name"],
                )
            else:
                self._record_event("info", f"会话结束并释放席位 {info['account_name']}", account=info["account_name"])
            return {"ok": True, "released": True}

    def set_strategy(self, strategy: str) -> dict[str, Any]:
        if strategy not in VALID_STRATEGIES:
            return {"ok": False, "error": f"不支持的策略：{strategy}"}
        with self._lock:
            self._save_strategy(strategy)
            self._record_event("info", f"切换 Antigravity 调度策略为 {strategy}")
            return {"ok": True, "strategy": strategy}

    def status(self) -> dict[str, Any]:
        with self._lock:
            self._prune_leases_locked()
            reg = self._load_registry()
            counts = self._active_counts_locked()
            now = time.time()
            per_account: dict[str, dict[str, Any]] = {}
            for p in reg.get("profiles") or []:
                aid = str(p["id"])
                cd_until = self._cooldowns.get(aid, 0.0)
                per_account[aid] = {
                    "active_sessions": counts.get(aid, 0),
                    "last_used_at": self._last_used.get(aid),
                    "cooldown_remaining": round(max(0.0, cd_until - now), 1) if cd_until > now else 0.0,
                }
            leases_list = [
                {
                    "session_id": l["lease_id"],
                    "branch": l["branch"],
                    "profile_name": l["account_name"],
                    "account_id": l["account_id"],
                    "model": l.get("model"),
                    "pid": l.get("pid"),
                    "started_at": l["started_at"],
                }
                for l in self._leases.values()
            ]
            return {
                "status": "ok",
                "pid": os.getpid(),
                "port": AGY_SCHED_PORT,
                "endpoint": f"http://{AGY_SCHED_HOST}:{AGY_SCHED_PORT}",
                "uptime_seconds": round(now - self.started_at, 1),
                "memory_mb": _read_rss_mb(os.getpid()),
                "strategy": str(reg.get("strategy") or DEFAULT_STRATEGY),
                "concurrency": len(self._leases),
                "active_accounts": sorted({l["account_name"] for l in self._leases.values()}),
                "leases": leases_list,
                "per_account": per_account,
                "events": list(self._events)[:60],
            }


class AgySchedulerServer(ThreadingHTTPServer):
    allow_reuse_address = True

    def __init__(self, engine: AgySchedulerEngine, host: str = AGY_SCHED_HOST, port: int = AGY_SCHED_PORT) -> None:
        if host not in ALLOWED_HOSTS:
            raise ValueError(f"安全限制：仅允许绑定本机回环地址，拒绝 {host}")
        self.engine = engine
        super().__init__((host, port), AgySchedulerHandler)


class AgySchedulerHandler(BaseHTTPRequestHandler):
    server: AgySchedulerServer

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _valid_host(self) -> bool:
        host = (self.headers.get("Host") or "").split(":")[0].strip().lower()
        return host in ALLOWED_HOSTS or host == ""

    def _send_json(self, code: int, payload: Any) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or "0")
        if length <= 0:
            return {}
        if length > 2 * 1024 * 1024:
            raise ValueError("请求体过大")
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def do_GET(self) -> None:  # noqa: N802
        if not self._valid_host():
            self._send_json(403, {"error": "invalid_host"})
            return
        if self.path.split("?")[0] in ("/api/status", "/api/health"):
            self._send_json(200, self.server.engine.status())
            return
        self._send_json(404, {"error": "not_found"})

    def do_POST(self) -> None:  # noqa: N802
        if not self._valid_host():
            self._send_json(403, {"error": "invalid_host"})
            return
        path = self.path.split("?")[0]
        try:
            body = self._read_json()
        except Exception as exc:
            self._send_json(400, {"ok": False, "error": str(exc)})
            return

        if path == "/api/lease":
            res = self.server.engine.lease(
                strategy=body.get("strategy"),
                model=body.get("model"),
                pid=body.get("pid"),
                cwd=body.get("cwd"),
                branch=body.get("branch"),
                account_id=body.get("account_id"),
            )
            self._send_json(200 if res.get("ok") else 409, res)
            return

        if path == "/api/pick":
            res = self.server.engine.pick_seat(
                strategy=body.get("strategy"),
                model=body.get("model"),
                account_id=body.get("account_id"),
            )
            self._send_json(200 if res.get("ok") else 409, res)
            return

        if path == "/api/release":
            res = self.server.engine.release(
                str(body.get("lease_id") or ""),
                rate_limited=bool(body.get("rate_limited", False)),
            )
            self._send_json(200, res)
            return

        if path == "/api/sync-accounts":
            accounts = body.get("accounts")
            if isinstance(accounts, list):
                self.server.engine.sync_accounts(accounts)
            self._send_json(200, {"ok": True})
            return

        if path == "/api/strategy":
            res = self.server.engine.set_strategy(str(body.get("strategy") or ""))
            self._send_json(200 if res.get("ok") else 400, res)
            return

        if path == "/api/shutdown":
            self._send_json(200, {"ok": True, "message": "正在停止 Antigravity 调度服务"})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return

        self._send_json(404, {"error": "not_found"})


def _http_json(method: str, path: str, body: dict[str, Any] | None = None, port: int = AGY_SCHED_PORT, timeout: float = 3.0) -> tuple[int, dict[str, Any]] | None:
    conn = http.client.HTTPConnection(AGY_SCHED_HOST, port, timeout=timeout)
    try:
        headers = {"Host": f"{AGY_SCHED_HOST}:{port}"}
        raw = None
        if body is not None:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=raw, headers=headers)
        resp = conn.getresponse()
        data = json.loads(resp.read().decode("utf-8") or "{}")
        return resp.status, data if isinstance(data, dict) else {}
    except Exception:
        return None
    finally:
        conn.close()


def _extract_model_arg(agy_args: list[str]) -> str | None:
    for i, a in enumerate(agy_args):
        if a == "--model" and i + 1 < len(agy_args):
            return agy_args[i + 1]
        if a.startswith("--model="):
            return a.split("=", 1)[1]
    return None


def _run_dispatched_cli(args: list[str]) -> int:
    strategy: str | None = None
    account_id: str | None = None
    agy_args: list[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            agy_args.extend(args[i + 1 :])
            break
        if a == "--strategy" and i + 1 < len(args):
            strategy = args[i + 1]
            i += 2
            continue
        if a == "--account" and i + 1 < len(args):
            account_id = args[i + 1]
            i += 2
            continue
        agy_args.append(a)
        i += 1

    model = _extract_model_arg(agy_args)
    cwd = os.getcwd()
    lease_payload = {
        "strategy": strategy,
        "model": model,
        "pid": os.getpid(),
        "cwd": cwd,
        "branch": Path(cwd).name,
        "account_id": account_id,
    }
    if _http_json("GET", "/api/status") is None and not _start_daemon_once():
        print(
            "[AGU] Antigravity 调度服务（127.0.0.1:4319）不可用，拉起一次仍失败，已停止启动，不会改用默认账号。\n"
            "指定账号的入口仍可用：agu --account <账号ID>、agy-personal、agy-withaurelis",
            file=sys.stderr,
        )
        return EX_UNAVAILABLE
    res = _http_json("POST", "/api/lease", lease_payload)
    if res is None:
        print("[AGU] 调度服务无响应，已停止启动，不会改用默认账号。", file=sys.stderr)
        return EX_UNAVAILABLE
    code, data = res
    if code != 200 or not data.get("ok"):
        print(f"[AGU] 调度失败：{data.get('error', f'HTTP {code}')}", file=sys.stderr)
        return EX_TEMPFAIL
    acc = data["account"]
    lease_id = data.get("lease_id")
    reason = data.get("reason", "")
    conc = data.get("concurrency", 1)
    if data.get("candidates") == 1:
        print(f"[AGU] 目前只有 1 个可用 Antigravity 席位（{acc['name']}），新会话都会分到它。", file=sys.stderr)

    mode = "default" if acc.get("mode") == "default" else str(acc.get("home_dir") or "")
    print(
        f"[AGU 调度] 席位: {acc['name']} ({acc.get('email') or '默认'}) · {reason} · 席位并发: {conc}",
        file=sys.stderr,
    )
    proc = subprocess.Popen([str(PROFILE_RUNNER), mode, *agy_args])
    try:
        rc = proc.wait()
        return rc
    except KeyboardInterrupt:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
        return 130
    finally:
        if lease_id:
            _http_json("POST", "/api/release", {"lease_id": lease_id, "rate_limited": False})


def _start_daemon_once() -> bool:
    """Start the scheduler daemon the same way the hub GUI does; True once it answers."""
    print("[AGU] 调度服务未运行，正在拉起并同步席位额度…", file=sys.stderr)
    try:
        from .adapters.antigravity import AntigravityAdapter

        AntigravityAdapter(HubStore())._start_scheduler_daemon()
    except Exception:  # noqa: BLE001 - any start failure means "unavailable" (exit 69), never a fallback
        return False
    return _http_json("GET", "/api/status") is not None


def run_daemon(port: int = AGY_SCHED_PORT) -> int:
    engine = AgySchedulerEngine()
    srv = AgySchedulerServer(engine, host=AGY_SCHED_HOST, port=port)

    def _stop(_sig: int, _frame: Any) -> None:
        threading.Thread(target=srv.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    try:
        srv.serve_forever(poll_interval=0.4)
    finally:
        srv.server_close()
    return 0


def _run_desktop_app_cli(args: list[str]) -> int:
    strategy: str | None = None
    account_id: str | None = None
    dry_run = False
    app_args: list[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            app_args.extend(args[i + 1 :])
            break
        if a == "--dry-run":
            dry_run = True
            i += 1
            continue
        if a == "--strategy" and i + 1 < len(args):
            strategy = args[i + 1]
            i += 2
            continue
        if a == "--account" and i + 1 < len(args):
            account_id = args[i + 1]
            i += 2
            continue
        if not a.startswith("-") and account_id is None and not app_args:
            account_id = a
            i += 1
            continue
        app_args.append(a)
        i += 1

    if _http_json("GET", "/api/status") is None and not _start_daemon_once():
        print(
            "[AGU-APP] Antigravity 调度服务（127.0.0.1:4319）不可用，拉起一次仍失败，已停止启动。",
            file=sys.stderr,
        )
        return EX_UNAVAILABLE

    res = _http_json(
        "POST",
        "/api/pick",
        {"strategy": strategy, "account_id": account_id},
    )
    if res is None:
        print("[AGU-APP] 调度服务无响应，已停止启动。", file=sys.stderr)
        return EX_UNAVAILABLE
    code, data = res
    if code != 200 or not data.get("ok"):
        print(f"[AGU-APP] 席位选择失败：{data.get('error', f'HTTP {code}')}", file=sys.stderr)
        return EX_TEMPFAIL

    acc = data["account"]
    reason = data.get("reason", "")
    mode = "default" if acc.get("mode") == "default" else str(acc.get("home_dir") or "")
    print(
        f"[AGU-APP] 桌面端席位: {acc['name']} ({acc['id']}) · {reason} · 目录: {mode}",
        file=sys.stderr,
    )
    if dry_run:
        return 0
    return subprocess.call([str(DESKTOP_APP_RUNNER), mode, *app_args])


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] == "serve":
        port = AGY_SCHED_PORT
        if len(args) >= 3 and args[1] == "--port":
            port = int(args[2])
        return run_daemon(port=port)
    if args and args[0] == "run":
        return _run_dispatched_cli(args[1:])
    if args and args[0] == "app":
        return _run_desktop_app_cli(args[1:])
    if args and args[0] == "status":
        res = _http_json("GET", "/api/status")
        if res is None:
            print(json.dumps({"status": "stopped"}, ensure_ascii=False))
            return 1
        print(json.dumps(res[1], ensure_ascii=False, indent=2))
        return 0
    return _run_dispatched_cli(args)


if __name__ == "__main__":
    raise SystemExit(main())
