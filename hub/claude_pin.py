"""Resolve a verified Claude identity to its immutable local egress."""
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import pwd
import subprocess
import sys
import tempfile
from datetime import datetime
from urllib.parse import urlsplit
from uuid import UUID

HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)
ROOT = HOME / ".local/share/claude-account-pin"
PINS = HOME / ".config/claude-account-pin/bindings.json"
CU = HOME / ".claude-unlimited"
ROUTES = {
    "company": (18925, HOME / ".local/share/ccam-browser/company-direct"),
    "personal": (18926, ROOT / "personal"),
}


class PinError(ValueError):
    pass


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def identity(name):
    if name.startswith("cu:"):
        matches = [p for p in read(CU / "config.json")["profiles"] if p["id"] == name[3:]]
        if len(matches) != 1 or matches[0]["kind"] != "oauth":
            raise PinError("CU 身份不明确")
        profile = matches[0]
        directory = Path(profile["claude_config_dir"])
    else:
        if not re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]*", name):
            raise PinError("无效账号")
        directory = HOME / ".claude" if name == "main" else HOME / ".local/share/ccam/profiles" / name
    account = read(directory / ".claude.json")["oauthAccount"]
    uid = str(UUID(account["accountUuid"]))
    if name.startswith("cu:") and uid != profile["account_uuid"]:
        raise PinError("CU 身份变化")
    return uid


def binding(name):
    db = read(PINS)
    uid = identity(name)
    if db["aliases"].get(name, uid) != uid or uid not in db["accounts"]:
        raise PinError("账号未绑定或身份已变更")
    key = db["accounts"][uid]
    route = db["routes"][key]
    port, directory = ROUTES[key]
    if hashlib.sha256((directory / "config.yaml").read_bytes()).hexdigest() != route["config_sha256"]:
        raise PinError("固定代理配置异常")
    return uid, route["ip"], port


def probe(port, host="api.anthropic.com"):
    # Direct CONNECT to the explicit listener. Ignore all ambient proxy and bypass lists.
    conn = http.client.HTTPSConnection("127.0.0.1", port, timeout=5)
    try:
        conn.set_tunnel(host, 443)
        conn.request("GET", "/cdn-cgi/trace", headers={"Host": host})
        res = conn.getresponse()
        if res.status != 200:
            raise PinError("出口探测失败")
        ips = re.findall(rb"^ip=([^\r\n]+)", res.read(4096), re.M)
        if len(ips) != 1:
            raise PinError("出口无法确认")
        return ips[0].decode("ascii")
    finally:
        conn.close()


def record(uid, ip, ok):
    directory = ROOT / "checks"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=directory, delete=False) as out:
        json.dump({"ip": ip, "ok": ok, "at": datetime.now().strftime("%m-%d %H:%M")}, out)
    os.replace(out.name, directory / uid)


def last_check(uid, ip):
    try:
        status = read(ROOT / "checks" / str(UUID(uid)))
        if status["ip"] == ip:
            return status["ok"], status["at"]
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        pass
    return None, None


def resolve(name):
    uid, ip, port = binding(name)
    ok = False
    try:
        if probe(port) != ip or binding(name) != (uid, ip, port):
            raise PinError("出口与绑定不符")
        ok = True
        return uid, f"http://127.0.0.1:{port}"
    finally:
        record(uid, ip, ok)


def browser(name, url):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.username is not None or parsed.port not in (443, None) or parsed.hostname not in {
        "claude.ai", "www.claude.ai", "platform.claude.com", "console.anthropic.com",
        "claude.com", "auth.anthropic.com", "platform.claude.ai",
    }:
        raise PinError("仅允许官方登录地址")
    uid, proxy = resolve(name)
    _, ip, port = binding(name)
    if probe(port, parsed.hostname) != ip:
        record(uid, ip, False)
        raise PinError("登录出口不一致")
    directory = ROOT / "browsers" / uid / proxy.rsplit(":", 1)[1]
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    subprocess.Popen(["/usr/bin/google-chrome", f"--user-data-dir={directory}", "--no-first-run",
                      "--no-default-browser-check", "--disable-quic", "--proxy-server=" + proxy,
                      "--force-webrtc-ip-handling-policy=disable_non_proxied_udp", "--new-window", url],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)


def main(args):
    try:
        if len(args) == 2 and args[0] == "resolve":
            print(resolve(args[1])[1])
        elif len(args) == 3 and args[0] == "browser":
            browser(args[1], args[2])
        else:
            return 2
        return 0
    except (OSError, ValueError, TypeError, KeyError, AttributeError, http.client.HTTPException) as exc:
        reason = str(exc) if isinstance(exc, PinError) else "缺少绑定、身份异常或代理不可达"
        print(f"Claude 固定 IP 检查未通过，已阻止请求（{reason}）", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
