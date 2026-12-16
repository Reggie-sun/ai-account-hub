"""GPT / Codex Platform Adapter — integrates GCAM, GU, GUD, Codex-LB, and read-only AURELIS Personal status."""

from __future__ import annotations

import os
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import subprocess
from typing import Any

from ..models import (
    AccountRecord,
    AlertItem,
    LogEntry,
    QuotaWindow,
    ServiceState,
    sanitize_text,
    to_iso,
)
from ..store import HubStore
from ..terminal import enriched_env, launch_in_terminal
from .base import AdapterError, PlatformAdapter


def _resolve_pool_root() -> Path:
    env_dir = os.environ.get("AI_HUB_CODEX_POOL_DIR")
    if env_dir:
        return Path(env_dir).expanduser()
    gcam_bin = shutil.which("gcam", path=enriched_env()["PATH"])
    if gcam_bin:
        cand = Path(gcam_bin).resolve().parent
        if (cand / "gcamp").is_dir():
            return cand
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
POOL_PYTHON = POOL_ROOT / ".venv/bin/python"
BRIDGE_SCRIPT = Path(__file__).resolve().parent / "gpt_bridge.py"

GPT_STRATEGIES = [
    {
        "id": "gu",
        "label": "会话优先 (gu · fill_first)",
        "description": "优先集中使用单个健康账号，收到明确额度拒绝且未开始输出时安全接替其他可用账号。",
        "group": "gcam",
    },
    {
        "id": "gud",
        "label": "并发轮询 (gud · round_robin)",
        "description": "新会话在可用账号池间轮询分配，子线程首次分配时优先避开父线程账号。",
        "group": "gcam",
    },
    {
        "id": "pinned",
        "label": "固定单号 (gcam <编号>)",
        "description": "锁定指定编号的账号启动终端，额度耗尽或不可用时直接停止，不自动换号。",
        "group": "gcam",
    },
]

_STATUS_MAP = {
    "可用": ("available", "可用"),
    "额度耗尽": ("exhausted", "额度耗尽"),
    "暂时限流": ("limited", "暂时限流"),
    "需重新登录": ("expired", "需重新登录"),
    "已停用": ("disabled", "已停用"),
    "后台暂停": ("paused", "后台暂停"),
    "额度未知": ("available", "可用（待同步）"),
    "available": ("available", "可用"),
    "exhausted": ("exhausted", "额度耗尽"),
    "limited": ("limited", "暂时限流"),
    "disabled": ("disabled", "已停用"),
    "login": ("expired", "需重新登录"),
    "unknown": ("unknown", "状态未知"),
}


class GptAdapter(PlatformAdapter):
    """Unified GPT / Codex adapter backed by GCAM / GU / GUD / Codex-LB."""

    platform_id = "gpt"
    display_name = "GPT / Codex"
    brand_icon = "/brands/openai.svg"
    brand_color = "#10A37F"
    status = "active"
    version = "1.0.0"
    description = "整合 GCAM / GU / GUD 本机 Codex-LB 账号池，并只读展示固定出口与 AURELIS Personal 状态"

    def __init__(self, store: HubStore) -> None:
        self.store = store

    def capabilities(self) -> dict[str, bool]:
        return {
            "list_accounts": True,
            "add_account": True,
            "reauth": True,
            "edit_note": True,
            "quota_5h": True,
            "quota_weekly": True,
            "credits_balance": True,
            "refresh_quota": True,
            "set_current": True,
            "scheduler_membership": True,
            "pause_resume": True,
            "remove_account": True,
            "strategy_switch": True,
            "service_control": True,
            "runtime_logs": True,
        }

    def _call_bridge(self, payload: dict[str, Any], timeout: int = 20) -> dict[str, Any]:
        if not POOL_PYTHON.is_file():
            raise AdapterError("未找到 codex-account-pool 运行环境 (.venv)")
        res = subprocess.run(
            [str(POOL_PYTHON), str(BRIDGE_SCRIPT)],
            input=json.dumps(payload, ensure_ascii=False),
            capture_output=True,
            text=True,
            timeout=timeout,
            env=enriched_env(),
            check=False,
        )
        raw = (res.stdout or "").strip()
        if raw:
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                data = {"error": sanitize_text(raw)}
        else:
            data = {"error": sanitize_text(res.stderr or "GCAM 桥接无返回")}
        if res.returncode != 0 or "error" in data:
            raise AdapterError(sanitize_text(str(data.get("error") or "GCAM 操作失败")))
        return data

    def _run_gcam_cli(self, args: list[str], timeout: int = 25) -> subprocess.CompletedProcess[str]:
        exe = shutil.which("gcam", path=enriched_env()["PATH"])
        if not exe:
            raise AdapterError("未找到 gcam 命令，请确认 ~/.local/bin/gcam 已安装。")
        return subprocess.run(
            [exe, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            env=enriched_env(),
            check=False,
        )

    def _aurelis_personal_status(self) -> ServiceState:
        """Strictly read-only health check for aurelis-personal-host.service."""
        installed = (Path.home() / ".config/systemd/user/aurelis-personal-host.service").is_file()
        running = False
        pid: int | None = None
        if shutil.which("systemctl"):
            res = subprocess.run(
                [
                    "systemctl",
                    "--user",
                    "show",
                    "aurelis-personal-host.service",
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
        line_name = "local"
        personal_dir = Path.home() / ".config/aurelis/personal-accounts"
        if personal_dir.is_dir():
            for sub in sorted(personal_dir.iterdir()):
                if sub.is_dir() and (sub / "line.json").is_file():
                    line_name = sub.name
                    break
        return ServiceState(
            id="aurelis-personal",
            name="AURELIS Personal 个人工作台",
            platform="gpt",
            managed_by_hub=False,
            installed=installed,
            running=running,
            pid=pid,
            endpoint=f"aurelis-personal://accounts/{line_name}",
            detail="独立运行（仅只读监测，本软件不会停止或修改其配置）" if running else "未运行（外部独立服务）",
            can_control=False,
        )

    def _read_offline_usage(self) -> dict[int, dict[str, Any]]:
        try:
            res = self._run_gcam_cli(["usage", "--json"], timeout=8)
            if res.returncode == 0 and res.stdout.strip():
                doc = json.loads(res.stdout)
                return {int(a["number"]): a for a in doc.get("accounts") or [] if "number" in a}
        except Exception:
            pass
        return {}

    def get_snapshot(self, *, force_refresh: bool = False, mask_emails: bool = True) -> dict[str, Any]:
        settings = self.store.get_settings()
        notes = self.store.get_notes()
        dispatch_mode = settings.get("gpt_dispatch_mode") or "gu"
        pinned_slot = settings.get("gpt_pinned_slot")

        bridge_error: str | None = None
        bridge: dict[str, Any] = {"running": False, "accounts": [], "slots": []}
        try:
            bridge = self._call_bridge({"cmd": "snapshot"}, timeout=15)
        except AdapterError as exc:
            bridge_error = str(exc)

        offline_usage = self._read_offline_usage()
        running = bool(bridge.get("running"))

        gcam_service = ServiceState(
            id="gcam-codex-lb",
            name="GPT / Codex 调度服务 (GCAM)",
            platform="gpt",
            managed_by_hub=True,
            installed=POOL_PYTHON.is_file(),
            running=running,
            pid=bridge.get("pid"),
            endpoint=f"http://127.0.0.1:{bridge.get('port', 24553)}",
            port=bridge.get("port", 24553),
            detail=(
                f"Codex-LB 运行中 · 活跃终端 {bridge.get('active_bindings', 0)}"
                if running
                else "已停止（可通过 gcam/gu/gud 或本界面按需启动）"
            ),
            can_control=True,
        )
        aurelis_service = self._aurelis_personal_status()

        accounts: list[AccountRecord] = []
        alerts: list[AlertItem] = []

        if running:
            raw_list = bridge.get("accounts") or []
        else:
            raw_list = []
            for s in bridge.get("slots") or []:
                num = int(s["number"])
                u = offline_usage.get(num, {})
                raw_list.append(
                    {
                        "number": num,
                        "alias": s.get("alias") or u.get("alias") or "",
                        "label": s.get("label") or f"账号 {num}",
                        "account_id": s.get("account_id"),
                        "enabled": bool(s.get("enabled", True)),
                        "source": s.get("source") or "oauth",
                        "plan_type": None,
                        "lb_status": None,
                        "lb_alias": "",
                        "deactivation_reason": None,
                        "routing_policy": "normal",
                        "computed_status": u.get("status") or ("disabled" if not s.get("enabled", True) else "unknown"),
                        "windows": (
                            {"10080": {"remaining_percent": u["weekly"], "resets_at": to_iso(u.get("reset_at"))}}
                            if u.get("weekly") is not None
                            else {}
                        ),
                        "credits": u.get("credits"),
                        "active_terminals": 0,
                        "updated_at": to_iso(u.get("updated_at")),
                        "last_used_at": s.get("last_used_at"),
                    }
                )

        for item in raw_list:
            num = int(item["number"])
            alias = str(item.get("alias") or "")
            display_id = str(num)
            display_name = f"账号 {alias}" if alias else item.get("label") or f"账号 {num}"
            windows = item.get("windows") or {}

            # 5h window (300 minutes) — honest None when backend doesn't report it
            w5 = windows.get("300")
            if w5 and w5.get("remaining_percent") is not None:
                rem5 = max(0.0, min(100.0, float(w5["remaining_percent"])))
                five_win = QuotaWindow(
                    remaining_percent=round(rem5, 1),
                    used_percent=round(100.0 - rem5, 1),
                    resets_at=to_iso(w5.get("resets_at")),
                    window_minutes=300,
                    known=True,
                    label="5小时",
                )
            else:
                five_win = QuotaWindow(known=False, window_minutes=300, label="5小时")

            # Weekly window (10080 minutes)
            ww = windows.get("10080")
            off_u = offline_usage.get(num, {})
            if ww and ww.get("remaining_percent") is not None:
                remw = max(0.0, min(100.0, float(ww["remaining_percent"])))
                week_win = QuotaWindow(
                    remaining_percent=round(remw, 1),
                    used_percent=round(100.0 - remw, 1),
                    resets_at=to_iso(ww.get("resets_at")),
                    window_minutes=10080,
                    known=True,
                    label="周额度",
                )
            elif off_u.get("weekly") is not None:
                remw = max(0.0, min(100.0, float(off_u["weekly"])))
                week_win = QuotaWindow(
                    remaining_percent=round(remw, 1),
                    used_percent=round(100.0 - remw, 1),
                    resets_at=to_iso(off_u.get("reset_at")),
                    window_minutes=10080,
                    known=True,
                    label="周额度",
                )
            else:
                week_win = QuotaWindow(known=False, window_minutes=10080, label="周额度")

            credits = item.get("credits")
            if credits is None and off_u.get("credits") is not None:
                credits = off_u["credits"]

            raw_st = str(item.get("computed_status") or "unknown")
            status, status_label = _STATUS_MAP.get(raw_st, ("unknown", raw_st))
            if status == "available" and week_win.remaining_percent is not None and week_win.remaining_percent <= 15:
                status = "warning"
                status_label = "余量偏低"

            err_reason: str | None = None
            if item.get("deactivation_reason"):
                err_reason = sanitize_text(str(item["deactivation_reason"]))
            elif status == "exhausted":
                err_reason = "本周计划额度已耗尽，等待窗口重置；未擅自开启积分自动续费。"
            elif status == "expired":
                err_reason = "授权失效或被撤销，需点击「登录/重新授权」通过官方页面重新验证。"
            elif status == "limited":
                err_reason = "触发上游限流，正在等待自动恢复。"
            elif status == "paused":
                err_reason = "已在 Codex-LB 后台手动暂停调度。"
            elif status == "disabled":
                err_reason = "已通过 gcam disable 移出新终端调度池。"

            note = notes.get(f"gpt:{display_id}") or str(item.get("lb_alias") or "")
            plan_raw = item.get("plan_type")
            plan = f"ChatGPT {str(plan_raw).capitalize()}" if plan_raw else None
            paused = item.get("lb_status") == "paused"
            is_current = bool(
                (dispatch_mode == "pinned" and pinned_slot == num)
                or (item.get("active_terminals", 0) > 0)
            )

            rec = AccountRecord(
                platform="gpt",
                id=display_id,
                slot=num,
                alias=alias or str(num),
                name=display_name,
                note=note,
                email=None,
                masked_email=str(item.get("label") or f"***{alias}"),
                plan=plan,
                five_hour=five_win,
                weekly=week_win,
                credits_balance=round(float(credits), 2) if credits is not None else None,
                credits_supported=True,
                status=status,
                status_label=status_label,
                error_reason=err_reason,
                is_current=is_current,
                in_scheduler=bool(item.get("enabled", True)),
                enabled=bool(item.get("enabled", True)) and not paused,
                paused=paused,
                priority=num,
                active_sessions=int(item.get("active_terminals") or 0),
                last_used_at=to_iso(item.get("last_used_at")),
                updated_at=to_iso(item.get("updated_at") or off_u.get("updated_at")),
                capabilities={
                    "reauth": True,
                    "edit_note": True,
                    "rename": False,
                    "refresh": True,
                    "set_current": True,
                    "toggle_scheduler": True,
                    "toggle_enabled": True,
                    "open_terminal": True,
                    "remove": running,
                },
                meta={
                    "gcam_slot": num,
                    "gcam_alias": alias,
                    "gcam_source": item.get("source"),
                    "lb_status": item.get("lb_status"),
                    "routing_policy": item.get("routing_policy"),
                    "is_pinned": dispatch_mode == "pinned" and pinned_slot == num,
                },
            )
            accounts.append(rec)

            if status in ("expired", "exhausted", "limited"):
                alerts.append(
                    AlertItem(
                        id=f"gpt-{display_id}-{status}",
                        platform="gpt",
                        severity="error" if status == "expired" else "warn",
                        title=f"GPT {display_name}（编号 {num}）{status_label}",
                        detail=err_reason or "请关注该账号状态",
                        account_id=display_id,
                        account_name=display_name,
                        timestamp=rec.updated_at,
                        action_label="重新授权" if status == "expired" else "查看详情",
                        action_type="reauth" if status == "expired" else "open_account",
                    )
                )

        if bridge_error:
            alerts.insert(
                0,
                AlertItem(
                    id="gpt-bridge-error",
                    platform="gpt",
                    severity="error",
                    title="GPT 账号池通信异常",
                    detail=bridge_error,
                ),
            )
        if bridge.get("fixed_us") and bridge.get("egress_valid") is False:
            alerts.append(
                AlertItem(
                    id="gpt-egress-invalid",
                    platform="gpt",
                    severity="error",
                    title="GPT 美国固定出口校验未通过",
                    detail="请核对固定 IP 面板与 gcam doctor --network，本软件未修改任何代理设置。",
                )
            )

        available_count = sum(1 for a in accounts if a.status in ("available", "warning"))
        current_account = next((a.name for a in accounts if a.is_current), None)
        if not current_account:
            first_avail = next((a.name for a in accounts if a.status in ("available", "warning") and a.in_scheduler), None)
            current_account = first_avail
        last_call = max((a.last_used_at for a in accounts if a.last_used_at), default=None)

        scheduler = {
            "platform": "gpt",
            "service": gcam_service.to_dict(),
            "current_strategy": dispatch_mode,
            "strategies": GPT_STRATEGIES,
            "settings": {
                "pinned_slot": pinned_slot,
                "fixed_us": bool(bridge.get("fixed_us")),
                "egress_name": bridge.get("egress_name") or "未绑定",
                "egress_proxy": bridge.get("egress_proxy"),
                "egress_valid": bridge.get("egress_valid"),
                "lb_routing_strategy": (bridge.get("settings") or {}).get("routingStrategy") or "round_robin",
                "lb_subagent_pref": (bridge.get("settings") or {}).get("subagentAccountPreference") or "always",
                "auto_redeem_credits": bool((bridge.get("settings") or {}).get("autoRedeemResetCreditsBeforeExpiry", False)),
            },
            "current_account": current_account,
            "active_accounts": [a.name for a in accounts if a.active_sessions > 0],
            "concurrency": int(bridge.get("active_bindings") or 0),
            "branch_pins": [],
            "notes": [
                "严格保留 GCAM 的 POLICY 不变式与美国固定 IP 出口配置，确保命令行 gcam / gu / gud 持续正常。",
                "AURELIS Personal 个人工作台独立运行，本界面仅提供只读状态展示与快捷打开入口。",
            ],
        }

        return {
            "platform": self.descriptor(),
            "accounts": [a.to_dict(mask_emails=mask_emails) for a in accounts],
            "services": [gcam_service.to_dict(), aurelis_service.to_dict()],
            "scheduler": scheduler,
            "alerts": [al.to_dict() for al in alerts],
            "summary": {
                "total": len(accounts),
                "available": available_count,
                "in_scheduler": sum(1 for a in accounts if a.in_scheduler and a.enabled),
                "current_account": current_account,
                "active_sessions": int(bridge.get("active_bindings") or 0),
                "last_used_at": last_call,
                "service_running": running,
                "aurelis_personal_running": aurelis_service.running,
                "fixed_us": bool(bridge.get("fixed_us")),
            },
            "error": bridge_error,
        }

    # --- Actions ---

    def platform_action(self, action: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = payload or {}
        if action == "add_account":
            res = launch_in_terminal(["gcam", "add"], title="GPT / Codex · 添加新账号")
            self.store.record_audit("gpt", "已启动 gcam add 终端登录流程")
            return {"ok": True, "message": "已打开终端执行 gcam add，请按官方页面完成授权。", **res}

        if action == "open_dashboard":
            res = self._run_gcam_cli(["dashboard"], timeout=15)
            if res.returncode != 0:
                raise AdapterError(sanitize_text(res.stderr or res.stdout or "打开 Codex-LB 后台失败"))
            self.store.record_audit("gpt", "打开本机 Codex-LB 管理后台")
            return {"ok": True, "message": "已在浏览器打开本机 Codex-LB 后台。"}

        if action == "open_aurelis_personal":
            desktop = Path.home() / ".local/share/applications/aurelis-personal-accounts.desktop"
            if shutil.which("gtk-launch") and desktop.is_file():
                subprocess.Popen(
                    ["gtk-launch", "aurelis-personal-accounts"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            else:
                subprocess.Popen(
                    ["/usr/bin/python3", "-B", "-E", "-s", str(Path.home() / ".local/share/aurelis-personal-accounts/app.py")],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            self.store.record_audit("gpt", "打开 AURELIS Personal 个人工作台")
            return {"ok": True, "message": "已请求打开 AURELIS Personal 个人工作台。"}

        if action == "launch_terminal":
            mode = str(payload.get("mode") or self.store.get_settings().get("gpt_dispatch_mode") or "gu")
            if mode == "gud":
                argv = ["gud"]
                title = "GPT / Codex · gud 并发分配"
            elif mode == "pinned":
                slot = payload.get("slot") or self.store.get_settings().get("gpt_pinned_slot") or 1
                argv = ["gcam", str(slot)]
                title = f"GPT / Codex · 固定账号 #{slot}"
            else:
                argv = ["gu"]
                title = "GPT / Codex · gu 会话优先"
            res = launch_in_terminal(argv, title=title, hold_after=False)
            self.store.record_audit("gpt", f"打开 Codex 终端（模式：{mode}）")
            return {"ok": True, "message": f"已启动 {title} 终端。", **res}

        return super().platform_action(action, payload)

    def account_action(
        self, account_id: str, action: str, payload: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        payload = payload or {}
        if not account_id.isdigit():
            raise AdapterError(f"无效的 GPT 账号编号：{account_id}")
        slot_num = int(account_id)

        if action == "set_note":
            note = self.store.set_note("gpt", account_id, str(payload.get("note") or ""))
            # Best-effort sync to Codex-LB alias if running
            try:
                self._call_bridge({"cmd": "account_op", "op": "alias", "slot": account_id, "extra": {"alias": note}})
            except AdapterError:
                pass
            self.store.record_audit("gpt", f"更新账号 #{slot_num} 备注", account=f"#{slot_num}")
            return {"ok": True, "note": note, "message": "已保存账号备注。"}

        if action == "refresh":
            # Strictly read-only re-sync (zero model quota consumed)
            self._call_bridge({"cmd": "snapshot"}, timeout=15)
            self.store.record_audit("gpt", f"刷新账号 #{slot_num} 只读状态", account=f"#{slot_num}")
            return {"ok": True, "message": f"已刷新 GPT 账号 #{slot_num} 的最新额度与状态。"}

        if action == "set_current":
            self.store.update_settings({"gpt_dispatch_mode": "pinned", "gpt_pinned_slot": slot_num})
            self.store.record_audit("gpt", f"将 #{slot_num} 设为当前优先固定账号", account=f"#{slot_num}")
            return {"ok": True, "message": f"已将编号 #{slot_num} 设为当前优先账号（启动终端将固定使用该账号）。"}

        if action in ("join_scheduler", "leave_scheduler"):
            op = "enable" if action == "join_scheduler" else "disable"
            res = self._run_gcam_cli([op, str(slot_num)], timeout=15)
            if res.returncode != 0:
                # Fallback to bridge when daemon is stopped (CLI gcam enable starts daemon)
                self._call_bridge({"cmd": "account_op", "op": op, "slot": account_id})
            verb = "加入" if op == "enable" else "退出"
            self.store.record_audit("gpt", f"账号 #{slot_num} 已{verb}自动调度池", account=f"#{slot_num}")
            return {"ok": True, "message": f"已将 GPT 账号 #{slot_num} {verb}自动调度（仅影响新终端）。"}

        if action in ("pause", "disable"):
            try:
                self._call_bridge({"cmd": "account_op", "op": "pause", "slot": account_id})
                msg = f"已在 Codex-LB 后台暂停 GPT 账号 #{slot_num}。"
            except AdapterError:
                self._call_bridge({"cmd": "account_op", "op": "disable", "slot": account_id})
                msg = f"服务未运行，已在调度配置中停用 GPT 账号 #{slot_num}。"
            self.store.record_audit("gpt", f"暂停/停用账号 #{slot_num}", account=f"#{slot_num}")
            return {"ok": True, "message": msg}

        if action in ("resume", "enable"):
            try:
                self._call_bridge({"cmd": "account_op", "op": "resume", "slot": account_id})
                msg = f"已恢复 GPT 账号 #{slot_num} 参与调度。"
            except AdapterError:
                self._call_bridge({"cmd": "account_op", "op": "enable", "slot": account_id})
                msg = f"已在调度配置中启用 GPT 账号 #{slot_num}。"
            self.store.record_audit("gpt", f"恢复/启用账号 #{slot_num}", account=f"#{slot_num}")
            return {"ok": True, "message": msg}

        if action == "reauth":
            res = launch_in_terminal(["gcam", "add", str(slot_num)], title=f"GPT / Codex · 重新授权 #{slot_num}")
            self.store.record_audit("gpt", f"启动账号 #{slot_num} 重新授权流程", account=f"#{slot_num}")
            return {"ok": True, "message": f"已打开终端执行 gcam add {slot_num}（严格校验原身份）。", **res}

        if action == "open_terminal":
            res = launch_in_terminal(["gcam", str(slot_num)], title=f"GPT / Codex · 账号 #{slot_num}", hold_after=False)
            self.store.record_audit("gpt", f"打开固定账号终端：#{slot_num}", account=f"#{slot_num}")
            return {"ok": True, "message": f"已打开固定使用账号 #{slot_num} 的 Codex 终端。", **res}

        if action == "remove":
            self._call_bridge({"cmd": "account_op", "op": "remove", "slot": account_id})
            self.store.set_note("gpt", account_id, "")
            self.store.record_audit("gpt", f"移除 GPT 账号 #{slot_num}", level="warn", account=f"#{slot_num}")
            return {"ok": True, "message": f"已移除 GPT 账号 #{slot_num}。"}

        return super().account_action(account_id, action, payload)

    def scheduler_action(self, action: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = payload or {}
        if action == "set_strategy":
            strategy = str(payload.get("strategy") or "")
            if strategy not in ("gu", "gud", "pinned"):
                raise AdapterError(f"不支持的 GPT 调度策略：{strategy}")
            patch: dict[str, Any] = {"gpt_dispatch_mode": strategy}
            if strategy == "pinned" and payload.get("pinned_slot"):
                patch["gpt_pinned_slot"] = int(payload["pinned_slot"])
            self.store.update_settings(patch)
            labels = {"gu": "会话优先 (gu)", "gud": "并发轮询 (gud)", "pinned": "固定单号"}
            self.store.record_audit("gpt", f"切换 GPT 调度模式为「{labels[strategy]}」")
            return {"ok": True, "message": f"GPT 调度模式已切换为「{labels[strategy]}」。"}
        return super().scheduler_action(action, payload)

    def service_action(self, action: str) -> dict[str, Any]:
        if action == "start":
            res = self._call_bridge({"cmd": "start"}, timeout=45)
            self.store.record_audit("gpt", "已启动 GPT / Codex 调度服务 (GCAM)", detail=f"PID {res.get('pid')}")
            return {"ok": True, "running": True, "message": "GPT / Codex 本地账号池服务已启动。"}

        if action == "stop":
            res = self._run_gcam_cli(["stop"], timeout=40)
            if res.returncode != 0:
                raise AdapterError(sanitize_text(res.stderr or res.stdout or "停止 GPT 调度服务失败"))
            self.store.record_audit("gpt", "已停止 GPT / Codex 调度服务 (GCAM)", level="warn")
            return {"ok": True, "running": False, "message": sanitize_text(res.stdout or "GPT / Codex 本地账号池已停止。")}

        if action == "restart":
            snap = self._call_bridge({"cmd": "snapshot"}, timeout=15)
            if snap.get("running"):
                stop_res = self._run_gcam_cli(["stop"], timeout=40)
                if stop_res.returncode != 0:
                    raise AdapterError(sanitize_text(stop_res.stderr or stop_res.stdout or "重启前停止服务失败"))
            start_res = self._call_bridge({"cmd": "start"}, timeout=45)
            self.store.record_audit("gpt", "已重启 GPT / Codex 调度服务 (GCAM)", detail=f"PID {start_res.get('pid')}")
            return {"ok": True, "running": True, "message": "GPT / Codex 本地账号池服务已重启。"}

        return super().service_action(action)

    def get_logs(self, limit: int = 80) -> list[LogEntry]:
        try:
            data = self._call_bridge({"cmd": "logs", "limit": limit}, timeout=10)
        except AdapterError:
            return []
        entries: list[LogEntry] = []
        for row in data.get("logs") or []:
            st = str(row.get("status") or "").lower()
            err = str(row.get("error_code") or "")
            level = "error" if (st not in ("ok", "success", "completed", "") or err) else "info"
            if err in ("rate_limit_exceeded", "quota_exceeded"):
                level = "warn"
            model = row.get("model") or "codex"
            lat = f"{row['latency_ms']}ms" if row.get("latency_ms") is not None else ""
            detail_parts = [p for p in (row.get("status"), err, row.get("failure_phase"), lat) if p]
            entries.append(
                LogEntry(
                    timestamp=to_iso(row.get("timestamp")) or datetime.now(timezone.utc).isoformat(),
                    platform="gpt",
                    source="gcam-request-meta",
                    level=level,
                    message=f"{row.get('account', '池账号')} · {model}",
                    detail=" · ".join(str(p) for p in detail_parts),
                    account=row.get("account"),
                )
            )
        return entries

    def run_diagnostics(self) -> dict[str, Any]:
        res = self._run_gcam_cli(["doctor"], timeout=20)
        lines = [sanitize_text(l, 220) for l in (res.stdout or res.stderr).splitlines() if l.strip()]
        return {
            "platform": "gpt",
            "ok": res.returncode == 0,
            "summary": "GCAM 与固定出口检查完成" if res.returncode == 0 else "发现需关注的项",
            "lines": lines[:60],
        }
