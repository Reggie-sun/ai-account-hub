"""Sanitized helper invoked under codex-account-pool/.venv for Codex-LB UDS management.

Never exposes tokens, passwords, cookies, or prompt payloads.
Never mutates Codex-LB POLICY keys enforced by gcamp/control.py.
"""

from __future__ import annotations

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys

def _resolve_pool_root() -> Path:
    env_dir = os.environ.get("AI_HUB_CODEX_POOL_DIR")
    if env_dir:
        return Path(env_dir).expanduser()
    home = Path.home()
    for cand in (
        home / "vscode_folder/codex-account-pool",
        home / "codex-account-pool",
        Path(__file__).resolve().parent.parent.parent.parent / "codex-account-pool",
    ):
        if (cand / "gcamp").is_dir():
            return cand
    return home / "codex-account-pool"


POOL_ROOT = _resolve_pool_root()
if str(POOL_ROOT) not in sys.path:
    sys.path.insert(0, str(POOL_ROOT))

from gcamp import accounts as ac  # noqa: E402
from gcamp import egress  # noqa: E402
from gcamp.control import DATA, Admin, Problem, load, locked, save  # noqa: E402


def _read_request_logs(root: Path, slot_by_id: dict[str, dict], limit: int = 80) -> list[dict]:
    db_path = root / "store.db"
    if not db_path.is_file():
        return []
    uri = db_path.as_uri() + "?mode=ro"
    rows = []
    try:
        with closing(sqlite3.connect(uri, uri=True, timeout=1.5)) as db:
            cur = db.execute(
                """SELECT requested_at, account_id, model, status, error_code,
                          upstream_status_code, latency_ms, failure_phase
                   FROM request_logs
                   WHERE deleted_at IS NULL
                   ORDER BY id DESC
                   LIMIT ?""",
                (min(max(int(limit), 1), 200),),
            )
            for req_at, aid, model, status, err_code, up_code, latency, phase in cur.fetchall():
                slot = slot_by_id.get(aid or "")
                acct_label = (
                    f"#{slot['number']} ({slot.get('alias') or slot.get('label')})"
                    if slot
                    else "池账号"
                )
                rows.append(
                    {
                        "timestamp": req_at,
                        "account": acct_label,
                        "model": model or "",
                        "status": status or "",
                        "error_code": err_code or "",
                        "upstream_status": up_code,
                        "latency_ms": latency,
                        "failure_phase": phase or "",
                    }
                )
    except sqlite3.Error:
        return []
    return rows


def _last_used_by_account(root: Path) -> dict[str, str]:
    db_path = root / "store.db"
    if not db_path.is_file():
        return {}
    uri = db_path.as_uri() + "?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True, timeout=1.5)) as db:
            return {
                str(r[0]): str(r[1])
                for r in db.execute(
                    "SELECT account_id, MAX(requested_at) FROM request_logs WHERE account_id IS NOT NULL AND deleted_at IS NULL GROUP BY account_id"
                ).fetchall()
                if r[0] and r[1]
            }
    except sqlite3.Error:
        return {}


def _credits_by_account(root: Path) -> dict[str, float | None]:
    db_path = root / "store.db"
    if not db_path.is_file():
        return {}
    uri = db_path.as_uri() + "?mode=ro"
    out: dict[str, float | None] = {}
    try:
        with closing(sqlite3.connect(uri, uri=True, timeout=1.5)) as db:
            rows = db.execute(
                """SELECT u.account_id, u.credits_has, u.credits_unlimited, u.credits_balance
                   FROM usage_history u
                   INNER JOIN (
                       SELECT account_id, MAX(id) AS max_id
                       FROM usage_history
                       WHERE credits_has IS NOT NULL OR credits_unlimited IS NOT NULL OR credits_balance IS NOT NULL
                       GROUP BY account_id
                   ) latest ON u.id = latest.max_id"""
            ).fetchall()
            for aid, has, unlimited, balance in rows:
                if unlimited != 1 and (balance == 0 or has != 0) and balance is not None:
                    out[str(aid)] = float(balance)
    except sqlite3.Error:
        return {}
    return out


def _sanitize_account(slot: dict, row: dict | None, updated: dict, counts: dict, last_used: dict, credits: dict) -> dict:
    aid = slot.get("id")
    windows = ac.usage_windows(row or {}) if row else {}
    win_list = {}
    for minutes, (pct, reset_at) in windows.items():
        win_list[str(minutes)] = {"remaining_percent": pct, "resets_at": reset_at}
    return {
        "number": slot["number"],
        "alias": slot.get("alias") or "",
        "label": slot.get("label") or f"账号 {slot['number']}",
        "account_id": aid,
        "enabled": bool(slot.get("enabled", True)),
        "source": slot.get("source") or "oauth",
        "plan_type": (row or {}).get("planType"),
        "lb_status": (row or {}).get("status"),
        "lb_alias": (row or {}).get("alias") or "",
        "deactivation_reason": (row or {}).get("deactivationReason"),
        "routing_policy": (row or {}).get("routingPolicy") or "normal",
        "computed_status": ac.status(slot, row) if row else ("已停用" if not slot.get("enabled", True) else "需重新登录"),
        "windows": win_list,
        "credits": credits.get(aid) if aid else None,
        "active_terminals": int(counts.get(aid, 0)) if aid else 0,
        "updated_at": updated.get(aid) if aid else None,
        "last_used_at": last_used.get(aid) if aid else None,
    }


def cmd_snapshot() -> dict:
    slots = load(DATA / "slots.json", [])
    slot_by_id = {s["id"]: s for s in slots if s.get("id")}
    fixed_us = (DATA / "fixed-us").is_file()
    last_used = _last_used_by_account(DATA)
    credits = _credits_by_account(DATA)

    with closing(Admin(DATA)) as api:
        info = api.health()
        if not info:
            return {
                "running": False,
                "pid": None,
                "port": 24553,
                "fixed_us": fixed_us,
                "egress_proxy": egress.PROXY_URL if fixed_us else None,
                "egress_name": egress.NAME if fixed_us else None,
                "accounts": [],
                "slots": [
                    {
                        "number": s["number"],
                        "alias": s.get("alias") or "",
                        "label": s.get("label") or "",
                        "enabled": bool(s.get("enabled", True)),
                        "source": s.get("source") or "oauth",
                        "account_id": s.get("id"),
                        "last_used_at": last_used.get(s.get("id") or ""),
                    }
                    for s in slots
                ],
                "active_bindings": 0,
                "settings": {},
                "egress_valid": None,
            }

        api.connect(info)
        rows = {a["accountId"]: a for a in api.accounts()}
        live = ac.active_bindings(api)
        try:
            updated, counts = ac.observations(DATA, live)
        except sqlite3.OperationalError:
            updated, counts = {}, {}

        egress_valid = None
        if fixed_us:
            try:
                egress.validate(api.request(egress.PATH))
                egress_valid = True
            except Problem:
                egress_valid = False

        items = [
            _sanitize_account(s, rows.get(s.get("id")), updated, counts, last_used, credits)
            for s in sorted(slots, key=lambda x: x["number"])
        ]
        safe_settings = {
            "routingStrategy": api.settings.get("routingStrategy"),
            "subagentAccountPreference": api.settings.get("subagentAccountPreference"),
            "stickyThreadsEnabled": api.settings.get("stickyThreadsEnabled"),
            "autoRedeemResetCreditsBeforeExpiry": api.settings.get("autoRedeemResetCreditsBeforeExpiry"),
            "limitWarmupEnabled": api.settings.get("limitWarmupEnabled"),
        }
        return {
            "running": True,
            "pid": info.get("pid"),
            "port": info.get("port", 24553),
            "ready": bool(info.get("ready")),
            "fixed_us": fixed_us,
            "egress_proxy": egress.PROXY_URL if fixed_us else None,
            "egress_name": egress.NAME if fixed_us else None,
            "egress_valid": egress_valid,
            "active_bindings": len(live),
            "settings": safe_settings,
            "accounts": items,
        }


def cmd_start() -> dict:
    with locked(DATA), closing(Admin(DATA)) as api:
        api.start()
        info = api.health()
        return {"ok": True, "running": True, "pid": info.get("pid") if info else None, "port": api.port}


def cmd_account_op(op: str, slot_num: str, extra: dict) -> dict:
    with locked(DATA), closing(Admin(DATA)) as api:
        slots = load(DATA / "slots.json", [])
        slot = ac.get_slot(slots, slot_num)
        aid = slot.get("id")
        info = api.health()

        if op in ("enable", "disable"):
            slot["enabled"] = op == "enable"
            save(DATA / "slots.json", slots)
            if info and aid:
                api.connect(info)
                if op == "enable":
                    try:
                        api.request(f"accounts/{aid}/reactivate", "POST")
                    except Problem:
                        pass
            return {"ok": True, "enabled": slot["enabled"]}

        if not info:
            raise Problem("GPT 账号池服务 (Codex-LB) 未运行，请先启动服务后再执行此操作。")
        api.connect(info)
        if not aid:
            raise Problem("该槽位尚未绑定有效账号，请先重新登录。")

        if op == "pause":
            api.request(f"accounts/{aid}/pause", "POST")
            return {"ok": True, "paused": True}
        if op == "resume":
            api.request(f"accounts/{aid}/reactivate", "POST")
            if not slot.get("enabled", True):
                slot["enabled"] = True
                save(DATA / "slots.json", slots)
            return {"ok": True, "paused": False}
        if op == "alias":
            alias = str(extra.get("alias") or "").strip()[:80]
            api.request(f"accounts/{aid}/alias", "PUT", json={"alias": alias or None})
            return {"ok": True, "alias": alias}
        if op == "remove":
            live = ac.active_bindings(api)
            if any(aid in ids for ids in live.values()):
                raise Problem("仍有活跃终端正在使用该账号，无法移除。请先关闭对应终端。")
            api.request(f"accounts/{aid}", "DELETE")
            remaining = [s for s in slots if s["number"] != slot["number"]]
            save(DATA / "slots.json", remaining)
            return {"ok": True, "removed": slot["number"]}

        raise Problem(f"不支持的操作：{op}")


def cmd_logs(limit: int) -> dict:
    slots = load(DATA / "slots.json", [])
    slot_by_id = {s["id"]: s for s in slots if s.get("id")}
    return {"logs": _read_request_logs(DATA, slot_by_id, limit=limit)}


def main() -> int:
    os.umask(0o077)
    try:
        req = json.loads(sys.stdin.read() or "{}")
        cmd = req.get("cmd")
        if cmd == "snapshot":
            out = cmd_snapshot()
        elif cmd == "start":
            out = cmd_start()
        elif cmd == "account_op":
            out = cmd_account_op(str(req["op"]), str(req["slot"]), req.get("extra") or {})
        elif cmd == "logs":
            out = cmd_logs(int(req.get("limit", 80)))
        else:
            raise Problem(f"未知命令：{cmd}")
        print(json.dumps(out, ensure_ascii=False))
        return 0
    except Problem as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        return 2
    except Exception as exc:
        print(json.dumps({"error": f"本机 GPT 桥接异常 ({type(exc).__name__})"}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
