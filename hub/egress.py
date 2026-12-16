"""Read-only local egress IP observer for Claude, GPT / Codex, and Antigravity.

Reads live routing state from the local Mihomo Runtime Panel (127.0.0.1:8765/api/status)
and non-secret local config metadata. Never modifies proxy selectors, never reads proxy
secrets/passwords, and never consumes AI model quota.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import http.client
from ipaddress import ip_address
import json
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any
from urllib.parse import urlparse

from .models import sanitize_text
from .terminal import enriched_env

PANEL_HOST = "127.0.0.1"
PANEL_PORT = 8765
FIXED_US_PANEL_URL = f"http://{PANEL_HOST}:{PANEL_PORT}/#fixedUsPanel"

CLAUDE_COMPANY_CONFIG = Path.home() / ".local/share/ccam-browser/company-direct/config.yaml"
CLAUDE_PROFILES_DIR = Path.home() / ".local/share/ccam/profiles"
MIHOMO_RUNTIME_YAML = Path.home() / ".local/share/io.github.clash-verge-rev.clash-verge-rev/codex-mihomo-runtime.yaml"
AURELIS_PERSONAL_DIR = Path.home() / ".config/aurelis/personal-accounts"
ANTIGRAVITY_DESKTOP = Path.home() / ".local/share/applications/antigravity.desktop"

_IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")


def extract_ip(text: str | None) -> str | None:
    if not text:
        return None
    m = _IPV4_RE.search(str(text))
    if not m:
        return None
    try:
        return str(ip_address(m.group(0)))
    except ValueError:
        return None


def _fetch_mihomo_panel_status(timeout: float = 1.8) -> dict[str, Any] | None:
    conn = http.client.HTTPConnection(PANEL_HOST, PANEL_PORT, timeout=timeout)
    try:
        conn.request("GET", "/api/status", headers={"Host": f"{PANEL_HOST}:{PANEL_PORT}"})
        resp = conn.getresponse()
        if resp.status != 200:
            return None
        parsed = json.loads(resp.read().decode("utf-8"))
        if isinstance(parsed, dict) and parsed.get("ok") and isinstance(parsed.get("data"), dict):
            return parsed["data"]
        return None
    except (OSError, ValueError, http.client.HTTPException):
        return None
    finally:
        conn.close()


def _read_claude_company_egress() -> dict[str, Any]:
    """Read ONLY server IP and local listen port of claude-company-egress (no secrets)."""
    running = False
    if shutil.which("systemctl"):
        res = subprocess.run(
            ["systemctl", "--user", "is-active", "claude-company-egress.service"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        running = res.stdout.strip() == "active"

    port: int | None = None
    server_ip: str | None = None
    if CLAUDE_COMPANY_CONFIG.is_file():
        try:
            for line in CLAUDE_COMPANY_CONFIG.read_text(encoding="utf-8", errors="ignore").splitlines():
                stripped = line.strip()
                if stripped.startswith("mixed-port:") or stripped.startswith("port:"):
                    val = stripped.split(":", 1)[1].strip().strip("'\"")
                    if val.isdigit() and port is None:
                        port = int(val)
                elif stripped.startswith("server:"):
                    val = stripped.split(":", 1)[1].strip().strip("'\"")
                    ip = extract_ip(val)
                    if ip:
                        server_ip = ip
        except OSError:
            pass

    return {
        "available": bool(server_ip or running),
        "running": running,
        "ip": server_ip,
        "proxy": f"http://127.0.0.1:{port}" if port else None,
        "port": port,
        "label": "公司直连出口" if server_ip else "未配置",
    }


def _read_aurelis_personal_ip() -> dict[str, Any]:
    if not AURELIS_PERSONAL_DIR.is_dir():
        return {"ip": None, "line": None, "name": None}
    for cfg in sorted(AURELIS_PERSONAL_DIR.glob("*/line.json")):
        try:
            data = json.loads(cfg.read_text(encoding="utf-8"))
            ip = extract_ip(data.get("ipv4") or data.get("ip"))
            if ip:
                return {"ip": ip, "line": cfg.parent.name, "name": data.get("name")}
        except (OSError, json.JSONDecodeError):
            continue
    return {"ip": None, "line": None, "name": None}


def _read_listener_proxy_target(port_num: int) -> str | None:
    """Find the fixed proxy target configured for a local listener port in Mihomo runtime YAML."""
    if not MIHOMO_RUNTIME_YAML.is_file():
        return None
    try:
        lines = MIHOMO_RUNTIME_YAML.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return None
    for idx, line in enumerate(lines):
        if line.strip() == f"port: {port_num}":
            # Look a few lines below for `proxy:` within the same listener item
            for nxt in lines[idx + 1 : idx + 6]:
                s = nxt.strip()
                if s.startswith("- "):
                    break
                if s.startswith("proxy:"):
                    return s.split(":", 1)[1].strip().strip("'\"")
    return None


def _read_antigravity_proxy() -> dict[str, Any]:
    proxy_url: str | None = None
    if ANTIGRAVITY_DESKTOP.is_file():
        try:
            text = ANTIGRAVITY_DESKTOP.read_text(encoding="utf-8", errors="ignore")
            m = re.search(r"--proxy-server=(https?://127\.0\.0\.1:\d+)", text)
            if m:
                proxy_url = m.group(1)
        except OSError:
            pass
    port = None
    target_node = None
    if proxy_url:
        parsed = urlparse(proxy_url)
        port = parsed.port
        if port:
            target_node = _read_listener_proxy_target(port)
    return {
        "proxy": proxy_url,
        "port": port,
        "node": target_node,
        "ip": extract_ip(target_node),
    }


def collect_network_state(panel_data: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build read-only egress IP overview for all platforms."""
    data = panel_data if panel_data is not None else _fetch_mihomo_panel_status()
    panel_online = data is not None
    groups = (data or {}).get("proxyGroups") or {}
    chain = (data or {}).get("effectiveChain") or []
    fixed_auth_versions = (data or {}).get("fixedAuthVersions") or {}

    # GPT / Codex fixed US egress
    fixed_grp = groups.get("美国固定 IP") or {}
    gpt_node = fixed_grp.get("now")
    gpt_ip = extract_ip(gpt_node)
    auth_ver = fixed_auth_versions.get(gpt_node) if gpt_node else None
    aurelis_info = _read_aurelis_personal_ip()
    aurelis_grp = groups.get("AURELIS") or {}

    # Claude primary egress (follows PROXY -> 美国服务器 -> selected node)
    claude_chain = [str(c) for c in chain if c]
    claude_node = claude_chain[-1] if claude_chain else (groups.get("美国服务器") or {}).get("now")
    claude_ip = extract_ip(claude_node)
    claude_company = _read_claude_company_egress()

    # Antigravity detected proxy egress
    ag_proxy = _read_antigravity_proxy()
    if not ag_proxy["ip"] and ag_proxy["node"] and ag_proxy["node"] in groups:
        ag_proxy["ip"] = extract_ip((groups[ag_proxy["node"]] or {}).get("now"))

    return {
        "panel_online": panel_online,
        "panel_url": FIXED_US_PANEL_URL,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "effective_chain": claude_chain,
        "platforms": {
            "claude": {
                "ip": claude_ip,
                "node": claude_node,
                "chain": claude_chain,
                "proxy": "http://127.0.0.1:17897",
                "secondary": claude_company if claude_company["available"] else None,
            },
            "gpt": {
                "ip": gpt_ip,
                "node": gpt_node,
                "proxy": "http://127.0.0.1:17989",
                "chrome_proxy": "http://127.0.0.1:17987",
                "auth_ip_version": f"IPv{auth_ver}" if auth_ver in (4, 6) else None,
                "chat_ip_version": "IPv4" if gpt_ip else None,
                "candidates": fixed_grp.get("all") or [],
                "aurelis_ip": aurelis_info["ip"] or extract_ip(aurelis_grp.get("now")),
                "aurelis_node": aurelis_grp.get("now"),
                "aurelis_name": aurelis_info["name"],
            },
            "antigravity": {
                "ip": ag_proxy["ip"],
                "cli_ip": claude_ip,
                "node": ag_proxy["node"],
                "proxy": ag_proxy["proxy"],
            },
        },
    }


def _curl_trace_ip(proxy_url: str, url: str = "https://chatgpt.com/cdn-cgi/trace", timeout: int = 8) -> dict[str, Any]:
    """Read-only public trace IP check via curl through a specific local loopback proxy (no auth/quota)."""
    curl = shutil.which("curl")
    if not curl:
        return {"ok": False, "ip": None, "error": "未找到 curl"}
    try:
        res = subprocess.run(
            [curl, "-sS", "--max-time", str(timeout), "--proxy", proxy_url, url],
            capture_output=True,
            text=True,
            timeout=timeout + 2,
            check=False,
        )
        if res.returncode != 0:
            return {"ok": False, "ip": None, "error": sanitize_text(res.stderr or f"curl exit {res.returncode}", 120)}
        for line in res.stdout.splitlines():
            if line.startswith("ip="):
                raw_ip = line[3:].strip()
                parsed = ip_address(raw_ip)
                return {"ok": True, "ip": str(parsed), "version": f"IPv{parsed.version}", "error": None}
        return {"ok": False, "ip": None, "error": "未解析到回显 IP"}
    except Exception as exc:
        return {"ok": False, "ip": None, "error": sanitize_text(str(exc), 120)}


def probe_live_ips() -> dict[str, Any]:
    """On-demand public HTTP trace verification (zero credentials, zero model quota)."""
    net = collect_network_state()
    tasks: dict[str, tuple[str, str]] = {
        "claude_main": ("http://127.0.0.1:17897", "https://claude.ai/cdn-cgi/trace"),
        "gpt_chat": ("http://127.0.0.1:17989", "https://chatgpt.com/cdn-cgi/trace"),
        "gpt_auth": ("http://127.0.0.1:17989", "https://auth.openai.com/cdn-cgi/trace"),
        "gpt_api": ("http://127.0.0.1:17989", "https://api.openai.com/cdn-cgi/trace"),
    }
    comp = (net["platforms"]["claude"] or {}).get("secondary")
    if comp and comp.get("running") and comp.get("proxy"):
        tasks["claude_company"] = (comp["proxy"], "https://claude.ai/cdn-cgi/trace")
    ag = net["platforms"]["antigravity"]
    if ag and ag.get("proxy"):
        tasks["antigravity"] = (ag["proxy"], "https://www.cloudflare.com/cdn-cgi/trace")

    results: dict[str, Any] = {}
    with ThreadPoolExecutor(max_workers=len(tasks)) as pool:
        futs = {k: pool.submit(_curl_trace_ip, proxy, url) for k, (proxy, url) in tasks.items()}
        for k, fut in futs.items():
            try:
                results[k] = fut.result(timeout=12)
            except Exception as exc:
                results[k] = {"ok": False, "ip": None, "error": sanitize_text(str(exc), 120)}

    # Also verify GPT GCAM vs Chrome consistency via official `gcam doctor --network` when available
    gcam_net_ok: bool | None = None
    gcam_net_lines: list[str] = []
    gcam_bin = shutil.which("gcam", path=enriched_env()["PATH"])
    if gcam_bin:
        try:
            proc = subprocess.run(
                [gcam_bin, "doctor", "--network"],
                capture_output=True,
                text=True,
                timeout=18,
                env=enriched_env(),
                check=False,
            )
            gcam_net_ok = proc.returncode == 0
            gcam_net_lines = [line.strip() for line in (proc.stdout or proc.stderr).splitlines() if line.strip()]
        except Exception:
            gcam_net_ok = False

    return {
        "ok": True,
        "probed_at": datetime.now(timezone.utc).isoformat(),
        "results": results,
        "gcam_network_consistent": gcam_net_ok,
        "gcam_network_lines": gcam_net_lines[:10],
    }


def _read_claude_relay_hosts() -> dict[str, str]:
    """Read ONLY ANTHROPIC_BASE_URL hostname for Claude relay profiles (no secrets)."""
    hosts: dict[str, str] = {}
    if not CLAUDE_PROFILES_DIR.is_dir():
        return hosts
    for pdir in CLAUDE_PROFILES_DIR.iterdir():
        if not pdir.is_dir():
            continue
        sj = pdir / "settings.json"
        if not sj.is_file():
            continue
        try:
            data = json.loads(sj.read_text(encoding="utf-8"))
            env = data.get("env") or {}
            base_url = env.get("ANTHROPIC_BASE_URL")
            if isinstance(base_url, str) and base_url.strip():
                host = urlparse(base_url.strip()).hostname
                if host:
                    hosts[pdir.name] = host
        except (OSError, json.JSONDecodeError, ValueError):
            continue
    return hosts


def annotate_account_egress(platforms: dict[str, Any], network: dict[str, Any]) -> None:
    """Attach resolved read-only egress IP / route label onto each account record."""
    net_platforms = network.get("platforms") or {}
    claude_net = net_platforms.get("claude") or {}
    gpt_net = net_platforms.get("gpt") or {}
    claude_relays = _read_claude_relay_hosts()
    company_sec = claude_net.get("secondary") or {}

    for pid, pdata in platforms.items():
        accounts = pdata.get("accounts") or []
        if pid == "claude":
            for acc in accounts:
                name = str(acc.get("name") or acc.get("id") or "")
                if name.startswith("company") and company_sec.get("ip"):
                    port = company_sec.get("port")
                    acc["egress_ip"] = company_sec["ip"]
                    acc["egress_label"] = f"公司直连{f' :{port}' if port else ''}"
                elif name in claude_relays:
                    acc["egress_ip"] = None
                    acc["egress_label"] = f"中转 {claude_relays[name]}"
                else:
                    acc["egress_ip"] = claude_net.get("ip")
                    acc["egress_label"] = claude_net.get("node") or "主代理出口"
        elif pid == "gpt":
            auth_ver = gpt_net.get("auth_ip_version")
            route_suffix = f"固定 IP :17989{f' · 登录 {auth_ver}' if auth_ver else ''}"
            for acc in accounts:
                acc["egress_ip"] = gpt_net.get("ip")
                acc["egress_label"] = route_suffix if gpt_net.get("ip") else None
        elif pid == "antigravity":
            ag_net = net_platforms.get("antigravity") or {}
            cli_ip = ag_net.get("cli_ip") or claude_net.get("ip")
            desktop_ip = ag_net.get("ip")
            for acc in accounts:
                if acc.get("meta", {}).get("mode") == "default" and desktop_ip:
                    acc["egress_ip"] = desktop_ip
                    acc["egress_label"] = f"桌面 :17988 · CLI :17897 ({cli_ip or '—'})"
                else:
                    acc["egress_ip"] = cli_ip or desktop_ip
                    acc["egress_label"] = "独立隔离 CLI :17897" if cli_ip else None


def merge_probe_into_network(network: dict[str, Any], probe: dict[str, Any] | None) -> None:
    """Enrich network platform egress entries with verified live probe results."""
    if not probe:
        return
    network["last_probe"] = probe
    results = probe.get("results") or {}
    net_platforms = network.get("platforms") or {}

    claude = net_platforms.get("claude")
    if isinstance(claude, dict):
        cm = results.get("claude_main") or {}
        if cm.get("ok") and cm.get("ip"):
            claude["probed_ip"] = cm["ip"]
            if not claude.get("ip"):
                claude["ip"] = cm["ip"]
        cc = results.get("claude_company") or {}
        if cc.get("ok") and cc.get("ip") and isinstance(claude.get("secondary"), dict):
            claude["secondary"]["probed_ip"] = cc["ip"]

    gpt = net_platforms.get("gpt")
    if isinstance(gpt, dict):
        gc = results.get("gpt_chat") or {}
        if gc.get("ok") and gc.get("ip"):
            gpt["probed_ip"] = gc["ip"]
            if not gpt.get("ip"):
                gpt["ip"] = gc["ip"]
        ga = results.get("gpt_auth") or {}
        if ga.get("ok") and ga.get("ip"):
            gpt["auth_probed_ip"] = ga["ip"]

    ag = net_platforms.get("antigravity")
    if isinstance(ag, dict):
        agr = results.get("antigravity") or {}
        if agr.get("ok") and agr.get("ip"):
            ag["probed_ip"] = agr["ip"]
            # Prefer verified live exit IP over static YAML when listener differs in memory
            ag["ip"] = agr["ip"]


def open_fixed_ip_panel() -> dict[str, Any]:
    subprocess.Popen(
        ["xdg-open", FIXED_US_PANEL_URL],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    return {"ok": True, "url": FIXED_US_PANEL_URL, "message": "已在浏览器打开本机固定 IP 管理面板。"}
