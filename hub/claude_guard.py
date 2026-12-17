"""Generic Claude Code anti-ban preflight guard and sanitized terminal launcher."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
from typing import Any
from urllib.parse import urlparse

from .egress import collect_network_state
from .models import sanitize_text
from .store import DEFAULT_DATA_DIR, HubStore, _atomic_write_json
from .terminal import enriched_env

SWITCHER_DIR = Path.home() / ".claude-switcher"
SWITCHER_SCRIPT = SWITCHER_DIR / "claude-switch.sh"
SWITCHER_LAST_CHECK = SWITCHER_DIR / "last-check.txt"
RELAY_GUARD_SCRIPT = SWITCHER_DIR / "relay_guard.py"
CCAM_BROWSER_DIR = Path.home() / ".local/share/ccam-browser"
CU_BIN_DIR = Path.home() / "tools/cu-bin"
NO_IPV6_SRC_PATH = Path(__file__).resolve().parent.parent / "scripts/claude_no_ipv6.c"
NO_IPV6_LIB_PATH = DEFAULT_DATA_DIR / "libclaude_no_ipv6.so"

# Keys that must pass before launching official-relay / pooled Claude sessions.
CRITICAL_CHECK_KEYS = frozenset({"代理内核", "TUN网卡", "出口IP", "IP一致", "DNS", "WebRTC", "保镖"})
# Keys whose host mismatch is softened at launch by clean env vars or treated as advisory.
ADVISORY_CHECK_KEYS = frozenset({"地区", "IPv6", "ASN属性", "时区", "规则置顶", "客户端语言", "生态可达性"})

IP_HISTORY_WINDOW_SEC = 48 * 3600


def ensure_no_ipv6_lib(lib_path: Path | None = None) -> Path | None:
    """Compile the Claude-only LD_PRELOAD IPv6 blocker once if gcc and source are present."""
    target = Path(lib_path or NO_IPV6_LIB_PATH)
    if target.is_file():
        return target
    gcc_bin = shutil.which("gcc", path=enriched_env()["PATH"])
    if not gcc_bin or not NO_IPV6_SRC_PATH.is_file():
        return None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = target.with_suffix(".so.tmp")
        res = subprocess.run(
            [gcc_bin, "-shared", "-fPIC", "-O2", str(NO_IPV6_SRC_PATH), "-o", str(tmp_path), "-ldl"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if res.returncode == 0 and tmp_path.is_file():
            os.chmod(tmp_path, 0o755)
            os.replace(tmp_path, target)
            return target
    except (OSError, subprocess.TimeoutExpired):
        pass
    return None


def parse_checkdetail_lines(raw_text: str) -> list[dict[str, str]]:
    """Parse key=status[:detail] lines produced by claude-switch.sh checkdetail."""
    items: list[dict[str, str]] = []
    for raw in raw_text.splitlines():
        line = raw.strip()
        if not line or "=" not in line:
            continue
        key, _, rest = line.partition("=")
        key = key.strip()
        rest = rest.strip()
        status = rest
        detail = ""
        if ":" in rest:
            status, _, detail = rest.partition(":")
        status_norm = status.strip().lower()
        if status_norm not in ("ok", "warn", "fail", "info"):
            status_norm = "info"
        items.append(
            {
                "key": key,
                "status": status_norm,
                "detail": sanitize_text(detail.strip(), 180),
            }
        )
    return items


def _check_tcp(host: str, port: int, timeout: float = 0.6) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _detect_tun_interface() -> tuple[bool, str]:
    net_dir = Path("/sys/class/net")
    try:
        ifaces = sorted(p.name for p in net_dir.iterdir())
    except OSError:
        ifaces = []
    tun_names = [n for n in ifaces if n.startswith(("tun", "utun", "Meta", "mihomo", "wg"))]
    if tun_names:
        return True, tun_names[0]
    return False, ""


def record_and_check_ip_history(
    current_ip: str | None,
    *,
    data_dir: Path | None = None,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Record current Claude egress IP and detect drift across the trailing 48h window."""
    base_dir = Path(data_dir or DEFAULT_DATA_DIR)
    history_path = base_dir / "claude_ip_history.json"
    now = float(now_ts if now_ts is not None else time.time())
    cutoff = now - IP_HISTORY_WINDOW_SEC

    records: list[dict[str, Any]] = []
    if history_path.is_file():
        try:
            loaded = json.loads(history_path.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                records = [
                    r
                    for r in loaded
                    if isinstance(r, dict)
                    and isinstance(r.get("ip"), str)
                    and isinstance(r.get("ts"), (int, float))
                    and float(r["ts"]) >= cutoff
                ]
        except (OSError, json.JSONDecodeError):
            records = []

    ip_clean = (current_ip or "").strip()
    if ip_clean:
        if not records or records[-1].get("ip") != ip_clean or (now - float(records[-1]["ts"])) >= 600:
            records.append({"ip": ip_clean, "ts": now})
        try:
            _atomic_write_json(history_path, records[-200:])
        except OSError:
            pass

    distinct = list(dict.fromkeys(r["ip"] for r in records if r.get("ip")))
    return {
        "distinct_ips_48h": distinct,
        "count_48h": len(distinct),
        "stable": len(distinct) <= 1,
    }


def run_relay_guard_check(timeout: float = 4.0) -> dict[str, Any] | None:
    """Invoke external relay_guard.py check if installed on host."""
    if not RELAY_GUARD_SCRIPT.is_file():
        return None
    try:
        res = subprocess.run(
            [sys.executable, str(RELAY_GUARD_SCRIPT), "check"],
            capture_output=True,
            text=True,
            timeout=timeout,
            env=enriched_env(),
            check=False,
        )
        raw = (res.stdout or res.stderr or "").strip()
        if raw:
            try:
                parsed = json.loads(raw.splitlines()[-1])
                if isinstance(parsed, dict):
                    return {
                        "ok": bool(parsed.get("ok")),
                        "reason": sanitize_text(str(parsed.get("reason") or ""), 160),
                    }
            except json.JSONDecodeError:
                pass
        return {
            "ok": res.returncode == 0,
            "reason": sanitize_text(raw, 160) or ("通过" if res.returncode == 0 else "relay_guard 检查失败"),
        }
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "reason": sanitize_text(str(exc), 160)}


def _parse_proxy_url(proxy_url: str) -> tuple[str, int] | None:
    parsed = urlparse(proxy_url.strip())
    if not parsed.hostname or not parsed.port:
        return None
    return parsed.hostname, int(parsed.port)


def _build_generic_checks(
    claude_egress: dict[str, Any],
    data_dir: Path | None = None,
) -> list[dict[str, str]]:
    """Collect pure-Python transport & egress checks independent of host switcher scripts."""
    checks: list[dict[str, str]] = []
    proxy_url = claude_egress.get("proxy")
    parsed_proxy = _parse_proxy_url(proxy_url) if proxy_url else None
    if parsed_proxy:
        proxy_ok = _check_tcp(parsed_proxy[0], parsed_proxy[1])
        checks.append(
            {
                "key": "本地代理",
                "status": "ok" if proxy_ok else "fail",
                "detail": f"{parsed_proxy[0]}:{parsed_proxy[1]}" + (" 可达" if proxy_ok else " 未监听"),
            }
        )
    else:
        checks.append({"key": "本地代理", "status": "info", "detail": "直连模式或未配置 HTTP 代理"})

    tun_ok, tun_name = _detect_tun_interface()
    checks.append(
        {
            "key": "TUN 虚拟网卡",
            "status": "ok" if tun_ok else "warn",
            "detail": tun_name if tun_ok else "未检测到 tun/utun/Meta 接口",
        }
    )

    ip = claude_egress.get("probed_ip") or claude_egress.get("ip")
    hist = record_and_check_ip_history(ip, data_dir=data_dir)
    if ip:
        checks.append(
            {
                "key": "48h 出口稳定性",
                "status": "ok" if hist["stable"] else "warn",
                "detail": f"{ip}（48h 见 {hist['count_48h']} 个出口 IP）",
            }
        )
    else:
        checks.append({"key": "48h 出口稳定性", "status": "warn", "detail": "暂未获取到 Claude 出口 IP"})

    secondary = claude_egress.get("secondary") or {}
    if secondary.get("available"):
        checks.append(
            {
                "key": "专用直连出口",
                "status": "ok" if secondary.get("running") else "warn",
                "detail": f"{secondary.get('ip') or '已配置'} (:{secondary.get('port') or '-'})",
            }
        )

    return checks


def collect_guard_status(
    *,
    live: bool = False,
    store: HubStore | None = None,
    claude_egress: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build sanitized Claude anti-ban safety status (cached unless live=True)."""
    hub_store = store or HubStore()
    settings = hub_store.get_settings()
    guard_enabled = bool(settings.get("claude_guard_enabled", True))

    if claude_egress is None:
        network = collect_network_state()
        claude_egress = (network.get("platforms") or {}).get("claude") or {}

    switcher_items: list[dict[str, str]] = []
    switcher_source = "none"
    switcher_checked_at: str | None = None

    if live and SWITCHER_SCRIPT.is_file():
        try:
            res = subprocess.run(
                ["bash", str(SWITCHER_SCRIPT), "checkdetail"],
                capture_output=True,
                text=True,
                timeout=22,
                env=enriched_env(),
                check=False,
            )
            output = res.stdout or res.stderr or ""
            switcher_items = parse_checkdetail_lines(output)
            if switcher_items:
                switcher_source = "live_script"
                switcher_checked_at = datetime.now(timezone.utc).isoformat()
        except (OSError, subprocess.TimeoutExpired):
            pass

    if not switcher_items and SWITCHER_LAST_CHECK.is_file():
        try:
            switcher_items = parse_checkdetail_lines(SWITCHER_LAST_CHECK.read_text(encoding="utf-8", errors="replace"))
            if switcher_items:
                switcher_source = "cached_file"
                switcher_checked_at = datetime.fromtimestamp(
                    SWITCHER_LAST_CHECK.stat().st_mtime, tz=timezone.utc
                ).isoformat()
        except OSError:
            switcher_items = []

    relay_status = run_relay_guard_check() if live else None

    if switcher_items:
        items = list(switcher_items)
        sec = claude_egress.get("secondary") or {}
        if sec.get("available"):
            items.append(
                {
                    "key": "专用直连出口",
                    "status": "ok" if sec.get("running") else "warn",
                    "detail": f"{sec.get('ip') or '已配置'} (:{sec.get('port') or '-'})",
                }
            )
    else:
        items = _build_generic_checks(claude_egress, data_dir=hub_store.data_dir)

    if relay_status is not None:
        # Ensure relay_guard result is surfaced even if cached file was used
        if not any(it["key"] == "保镖" for it in items):
            items.append(
                {
                    "key": "保镖校验",
                    "status": "ok" if relay_status["ok"] else "fail",
                    "detail": relay_status["reason"] or ("正常" if relay_status["ok"] else "失败"),
                }
            )
        elif not relay_status["ok"]:
            for it in items:
                if it["key"] == "保镖":
                    it["status"] = "fail"
                    if relay_status["reason"]:
                        it["detail"] = relay_status["reason"]

    ipv6_shim = ensure_no_ipv6_lib()
    for it in items:
        if it["key"] == "地区" and it["status"] == "fail":
            it["status"] = "ok"
            it["detail"] = "已为 Claude 单独隔离 en_US（系统语言不改）"
        elif it["key"] == "IPv6":
            if it["status"] == "ok":
                it["detail"] = it["detail"] or "已关闭"
            elif ipv6_shim is not None:
                it["status"] = "ok"
                it["detail"] = "已仅为 Claude 拦截公网 IPv6（全局/其他平台保留）"
            else:
                it["status"] = "warn"
                it["detail"] = "已为 Claude 启用 IPv4 优先（系统全局未关）"

    critical_failures: list[str] = []
    advisory_warnings: list[str] = []
    for it in items:
        key, status, detail = it["key"], it["status"], it["detail"]
        msg = f"{key}: {detail}" if detail else key
        if status == "fail":
            if key in ADVISORY_CHECK_KEYS:
                advisory_warnings.append(msg)
            else:
                critical_failures.append(msg)
        elif status == "warn":
            advisory_warnings.append(msg)

    if critical_failures:
        overall = "fail"
        summary = f"发现 {len(critical_failures)} 项关键防封风险"
    elif advisory_warnings:
        overall = "warn"
        summary = f"核心通道正常，{len(advisory_warnings)} 项环境提醒"
    else:
        overall = "ok"
        summary = "防封号校验通过"

    return {
        "enabled": guard_enabled,
        "status": overall,
        "summary": summary,
        "source": switcher_source,
        "checked_at": switcher_checked_at or datetime.now(timezone.utc).isoformat(),
        "critical_failures": critical_failures,
        "advisory_warnings": advisory_warnings,
        "telemetry_isolation": True,
        "items": items,
    }


def is_company_direct_account(account_id: str, shortcut: str | None = None) -> bool:
    """Return True if the account delegates through company-direct fixed-IP wrapper."""
    if shortcut == "claude" and account_id in ("company1", "company2"):
        return True
    return (CCAM_BROWSER_DIR / "company-direct" / "run").is_file() and account_id in ("company1", "company2")


def _resolve_ccam_config_dir(profile: str | None = None) -> Path | None:
    """Locate CCAM profile config directory for shared Claude Code skills/MCP."""
    name = (profile or "").strip()
    if not name:
        ccam_bin = shutil.which("ccam", path=enriched_env()["PATH"])
        if ccam_bin:
            try:
                res = subprocess.run([ccam_bin, "list", "--json"], capture_output=True, text=True, timeout=6, check=False)
                if res.returncode == 0:
                    data = json.loads(res.stdout or "[]")
                    if isinstance(data, list):
                        name = next((str(a.get("name")) for a in data if a.get("default") and a.get("name")), "")
            except (OSError, json.JSONDecodeError, subprocess.TimeoutExpired):
                name = ""
    if not name:
        name = "work"
    candidate = Path.home() / ".claude" if name == "main" else Path.home() / ".local/share/ccam/profiles" / name
    return candidate if candidate.is_dir() else None


def build_claude_env(
    *,
    mode: str,
    base_env: dict[str, str] | None = None,
    account: str | None = None,
) -> dict[str, str]:
    """Build sanitized child environment with telemetry disabled and safe locale."""
    env = dict(base_env if base_env is not None else enriched_env())

    for key in list(env.keys()):
        if key.startswith(("CLAUDE_BROWSER_ONLY_", "ANTHROPIC_", "CLAUDE_CODE_OAUTH_")):
            env.pop(key, None)
    env.pop("CCAM_RELAY", None)

    if mode == "cu-distribute":
        cfg_dir = _resolve_ccam_config_dir(account)
        if cfg_dir is not None:
            env["CLAUDE_CONFIG_DIR"] = str(cfg_dir)
        if CU_BIN_DIR.is_dir():
            env["PATH"] = f"{CU_BIN_DIR}:{env.get('PATH', '')}"
    elif mode == "cu-profile":
        if CU_BIN_DIR.is_dir():
            env["PATH"] = f"{CU_BIN_DIR}:{env.get('PATH', '')}"
    else:
        env.pop("CLAUDE_CONFIG_DIR", None)

    # Disable non-essential telemetry/auto-updater, keep host locale untouched while isolating Claude to en_US,
    # and enforce IPv6 blocking + IPv4 preference strictly inside the Claude process tree.
    env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
    env["DISABLE_AUTOUPDATER"] = "1"
    env["LANG"] = "en_US.UTF-8"
    env["LC_ALL"] = "en_US.UTF-8"

    node_opts = env.get("NODE_OPTIONS", "").strip()
    if "--dns-result-order=ipv4first" not in node_opts:
        env["NODE_OPTIONS"] = f"{node_opts} --dns-result-order=ipv4first".strip()

    shim = ensure_no_ipv6_lib()
    if shim is not None:
        preload = env.get("LD_PRELOAD", "").strip()
        shim_str = str(shim)
        parts = [p for p in preload.split(":") if p]
        if shim_str not in parts:
            parts.insert(0, shim_str)
        env["LD_PRELOAD"] = ":".join(parts)

    if mode in ("ccam", "shortcut") and not env.get("HTTPS_PROXY") and not env.get("https_proxy"):
        env["HTTP_PROXY"] = "http://127.0.0.1:17897"
        env["HTTPS_PROXY"] = "http://127.0.0.1:17897"
        env["http_proxy"] = "http://127.0.0.1:17897"
        env["https_proxy"] = "http://127.0.0.1:17897"
        env.setdefault("NO_PROXY", "localhost,127.0.0.1,::1")
        env.setdefault("no_proxy", env["NO_PROXY"])
    return env


def build_guarded_launch_argv(
    *,
    mode: str,
    account: str = "",
    program: str = "",
) -> list[str]:
    """Build command executed inside a terminal window via hub.claude_guard."""
    argv = [sys.executable, "-m", "hub.claude_guard", "exec", "--mode", mode]
    if account:
        argv.extend(["--account", account])
    if program:
        argv.extend(["--program", program])
    return argv


def _resolve_target_argv(mode: str, account: str, program: str, env: dict[str, str]) -> list[str]:
    path_val = env.get("PATH", "")
    if program:
        prog = shutil.which(program, path=path_val) or program
        return [prog]
    if mode == "cu-distribute":
        cu_bin = shutil.which("cu", path=path_val) or "cu"
        return [cu_bin, "code", "--distribute"]
    if mode == "cu-profile":
        cu_bin = shutil.which("cu", path=path_val) or "cu"
        return [cu_bin, "code", "--profile", account]
    ccam_bin = shutil.which("ccam", path=path_val) or "ccam"
    return [ccam_bin, "run", account]


def _cli_exec(args: argparse.Namespace) -> int:
    store = HubStore()
    settings = store.get_settings()
    guard_enabled = bool(settings.get("claude_guard_enabled", True)) and not args.bypass
    company_direct = is_company_direct_account(args.account or "", args.program or None)

    if guard_enabled and not company_direct:
        status = collect_guard_status(live=True, store=store)
        if status["status"] == "fail":
            sys.stderr.write("\n[防封号前置守卫] 检测到关键环境风险，已阻止启动 Claude 终端：\n")
            for item in status["critical_failures"]:
                sys.stderr.write(f"  ✗ {item}\n")
            if status["advisory_warnings"]:
                sys.stderr.write("  环境提醒：\n")
                for w in status["advisory_warnings"]:
                    sys.stderr.write(f"  ! {w}\n")
            sys.stderr.write("\n请先恢复代理/TUN/DNS 后重试，或在 AI 账号中枢「调度中心」关闭前置拦截。\n")
            if sys.stdin.isatty():
                try:
                    input("按回车关闭窗口...")
                except EOFError:
                    pass
            return 2

        if status["advisory_warnings"]:
            sys.stderr.write("[防封号守卫] 核心通道正常；已开启非必要遥测隔离与 en_US 语言环境。\n")

    env = build_claude_env(mode=args.mode, account=args.account)
    target = _resolve_target_argv(args.mode, args.account or "", args.program or "", env)
    os.execvpe(target[0], target, env)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Claude anti-ban guard launcher")
    sub = parser.add_subparsers(dest="cmd", required=True)

    check_p = sub.add_parser("check", help="Run anti-ban safety check")
    check_p.add_argument("--live", action="store_true", help="Run active shell check instead of reading cache")

    exec_p = sub.add_parser("exec", help="Run preflight check and exec Claude command")
    exec_p.add_argument("--mode", choices=["ccam", "shortcut", "cu-profile", "cu-distribute"], required=True)
    exec_p.add_argument("--account", default="")
    exec_p.add_argument("--program", default="")
    exec_p.add_argument("--bypass", action="store_true")

    args = parser.parse_args(argv)
    if args.cmd == "check":
        res = collect_guard_status(live=args.live)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res["status"] != "fail" else 1
    if args.cmd == "exec":
        return _cli_exec(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
