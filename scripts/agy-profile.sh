#!/usr/bin/env bash
set -euo pipefail

if [ $# -lt 1 ]; then
  echo "Usage: agy-profile.sh <home_dir|default> [agy args...]" >&2
  exit 2
fi

REAL_HOME="${HOME}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

mode="$1"
shift
# The official binary, never the ~/.local/bin/agy dispatcher (that would re-enter the hub). A dedicated
# variable name, so an unrelated AGY_BIN in the caller's environment (agy-staff sets one) is not inherited.
bin="${AI_HUB_AGY_BIN:-$REAL_HOME/.local/bin/agy.real}"
if [ ! -x "$bin" ]; then
  echo "未找到 agy CLI（$bin），请先安装或设置 AI_HUB_AGY_BIN。" >&2
  exit 127
fi
# Seat already assigned: an `agy` started inside this session stays on this seat instead of re-entering the hub.
export AI_HUB_AGY_SEAT=1
# Only an explicit `agy update` may replace the binary; background auto-update could overwrite the dispatcher.
if [ "${1:-}" != update ]; then
  export AGY_CLI_DISABLE_AUTO_UPDATE=1
fi

# Always clear gateway overrides so local Google OAuth sign-in is used cleanly.
unset AGY_LLM_GATEWAY_URL AGY_LLM_GATEWAY_API_KEY AGY_LLM_GATEWAY_HEADERS
unset AGY_LLM_GATEWAY_MODELS AGY_LLM_GATEWAY_WIRE_PROTOCOL AGY_LLM_GATEWAY_CA_CERT
unset GEMINI_API_KEY GOOGLE_API_KEY GOOGLE_APPLICATION_CREDENTIALS

# Resolve against the real desktop before HOME switches to an isolated seat.
desktop_proxy="$(/usr/bin/python3 -I "$SCRIPT_DIR/../hub/agy_proxy.py")"
default_proxy="${desktop_proxy:-http://127.0.0.1:17897}"
export HTTP_PROXY="${HTTP_PROXY:-${http_proxy:-$default_proxy}}"
export HTTPS_PROXY="${HTTPS_PROXY:-${https_proxy:-$default_proxy}}"
export http_proxy="${http_proxy:-$HTTP_PROXY}"
export https_proxy="${https_proxy:-$HTTPS_PROXY}"
export NO_PROXY="${NO_PROXY:-${no_proxy:-localhost,127.0.0.1,::1}}"
export no_proxy="${no_proxy:-$NO_PROXY}"

if [ "$mode" = "default" ]; then
  exec "$bin" "$@"
fi

home_dir="$mode"
mkdir -p -m 700 "$home_dir" "$home_dir/run" "$home_dir/.config" "$home_dir/.local/share" "$home_dir/.cache" "$home_dir/.local/state"

# If this isolated seat was authenticated via an isolated Antigravity Desktop App instance,
# sync its unified OAuth token so `agy` CLI recognizes it without logging in twice.
standalone_tok="$home_dir/.gemini/jetski-standalone-oauth-token-unified"
cli_tok="$home_dir/.gemini/antigravity-cli/antigravity-oauth-token-unified"
if [ -f "$standalone_tok" ] && { [ ! -f "$cli_tok" ] || [ "$standalone_tok" -nt "$cli_tok" ]; }; then
  mkdir -p -m 700 "$home_dir/.gemini/antigravity-cli"
  install -m 600 "$standalone_tok" "$cli_tok"
fi

export HOME="$home_dir"
export XDG_CONFIG_HOME="$home_dir/.config"
export XDG_DATA_HOME="$home_dir/.local/share"
export XDG_CACHE_HOME="$home_dir/.cache"
export XDG_STATE_HOME="$home_dir/.local/state"
export XDG_RUNTIME_DIR="$home_dir/run"

# Sign-in only: force a clean, per-seat isolated browser window so the right Google
# account is chosen (never silently reuse the personal account already logged in).
is_interactive_login=0
if [ "${1:-}" = "login" ]; then
  is_interactive_login=1
  for arg in "${@:2}"; do
    case "$arg" in
      --status|-h|--help) is_interactive_login=0 ;;
    esac
  done
fi

# Isolate from the desktop D-Bus/gnome-keyring without spawning a private dbus-daemon
# (a private dbus-daemon still auto-activates org.freedesktop.secrets and stalls 5s
# per invocation waiting on keyring unlock). Pointing at a nonexistent unix socket
# fails dial immediately (<1ms) so agy falls back cleanly to file-based unified
# token storage inside $HOME/.gemini.
export DBUS_SESSION_BUS_ADDRESS="unix:path=$home_dir/run/dbus-disabled"

if [ "$is_interactive_login" -ne 1 ]; then
  exec "$bin" "$@"
fi

export PATH="$SCRIPT_DIR/agy-login-browser:$PATH"
export AGY_LOGIN_SEAT_DIR="$home_dir"

raw_log="$home_dir/last-login.log"
result_json="$home_dir/last-login.json"
login_chrome_dir="$home_dir/.cache/login-chrome"
umask 077

# If the previous login already succeeded, start a fresh seat browser profile;
# if the previous login failed/timed out, preserve login-chrome so 2FA isn't repeated.
if [ -f "$result_json" ] && /usr/bin/python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); sys.exit(0 if d.get("ok") is True else 1)' "$result_json" 2>/dev/null; then
  rm -rf -- "$login_chrome_dir"
fi

cleanup_login_chrome() {
  [ -d "$login_chrome_dir" ] || return 0
  local lock_target="" chrome_pid=""
  if [ -L "$login_chrome_dir/SingletonLock" ]; then
    lock_target="$(readlink "$login_chrome_dir/SingletonLock" 2>/dev/null || true)"
    chrome_pid="${lock_target##*-}"
  fi
  if [[ "$chrome_pid" =~ ^[0-9]+$ ]] && kill -0 "$chrome_pid" 2>/dev/null; then
    local stale_dir="$home_dir/.cache/.login-chrome-cleanup.$$.$(date +%s)"
    if mv -- "$login_chrome_dir" "$stale_dir" 2>/dev/null; then
      setsid /bin/bash -c '
        pid="$1"; dir="$2"; i=0
        while kill -0 "$pid" 2>/dev/null && [ "$i" -lt 300 ]; do
          sleep 2; i=$((i + 1))
        done
        rm -rf -- "$dir"
      ' _ "$chrome_pid" "$stale_dir" >/dev/null 2>&1 </dev/null &
    fi
  else
    rm -rf -- "$login_chrome_dir"
  fi
}

write_login_state() {
  local mode_arg="$1"
  local rc_arg="$2"
  /usr/bin/python3 -I - "$raw_log" "$result_json" "$mode_arg" "$rc_arg" "$$" <<'PY' || true
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys

raw_path = Path(sys.argv[1])
out_path = Path(sys.argv[2])
mode_arg = sys.argv[3]
rc = int(sys.argv[4])
pid = int(sys.argv[5])

if mode_arg == "in_progress":
    payload = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "in_progress": True,
        "pid": pid,
        "ok": None,
        "exit_code": None,
        "summary": "",
        "log_path": str(raw_path),
    }
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    sys.exit(0)

text = raw_path.read_text(encoding="utf-8", errors="replace") if raw_path.is_file() else ""
text = re.sub(r"\x1b\[[0-9;?]*[ -/]*[@-~]", "", text).replace("\r", "")
lines = []
for ln in text.splitlines():
    s = ln.strip()
    if not s:
        continue
    if s.startswith(("Script started on ", "Script done on ", "脚本启动于 ", "脚本完成于 ")):
        continue
    s = re.sub(r"([?&](?:code|token|access_token|refresh_token)=)[^&\s]+", r"\1<redacted>", s)
    lines.append(s)

raw_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
summary = ""
verify_url = ""
full_text = "\n".join(lines)
for m_url in re.finditer(r"https://(?:accounts\.google\.com|developers\.google\.com|antigravity\.google)/[^\s)\"'<>]+", full_text):
    cand = m_url.group(0).rstrip(".,;)")
    if "/o/oauth2/auth" not in cand:
        verify_url = cand

if rc != 0:
    for ln in reversed(lines):
        if re.search(r"(?i)^error:|account verification is required|failed|timed out|deadline exceeded|no plan found|cancelled|invalid_grant|not eligible|refused|enter plan number", ln):
            summary = ln
            break
    if not summary and lines:
        summary = lines[-1]
else:
    for ln in reversed(lines):
        if ln.startswith("Signed in"):
            summary = ln
            break

payload = {
    "timestamp": datetime.now(timezone.utc).isoformat(),
    "in_progress": False,
    "interrupted": mode_arg == "interrupted",
    "exit_code": rc,
    "ok": rc == 0,
    "summary": summary[:300],
    "verify_url": verify_url or None,
    "log_path": str(raw_path),
}
out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
PY
}

login_finalized=0
child_pid=""
on_signal() {
  local sig_rc="$1"
  if [ -n "$child_pid" ] && kill -0 "$child_pid" 2>/dev/null; then
    kill -TERM "$child_pid" 2>/dev/null || true
    wait "$child_pid" 2>/dev/null || true
  fi
  if [ "$login_finalized" -eq 0 ]; then
    login_finalized=1
    write_login_state "interrupted" "$sig_rc"
  fi
  exit "$sig_rc"
}
trap 'on_signal 129' HUP
trap 'on_signal 130' INT
trap 'on_signal 143' TERM

run_once() {
  : > "$raw_log"
  write_login_state "in_progress" 0
  if command -v script >/dev/null 2>&1; then
    printf -v quoted_cmd '%q ' "$bin" "$@"
    set +e
    script -q -e -c "$quoted_cmd" "$raw_log" <&0 &
    child_pid=$!
    wait "$child_pid"
    rc=$?
    child_pid=""
    set -e
  else
    set +e
    "$bin" "$@" <&0 2>&1 | tee "$raw_log" &
    child_pid=$!
    wait "$child_pid"
    rc=$?
    child_pid=""
    set -e
  fi
  write_login_state "done" "$rc"
}

rc=1
while true; do
  run_once "$@"
  if [ "$rc" -eq 0 ]; then
    login_finalized=1
    cleanup_login_chrome
    echo ""
    echo "[AI 账号中枢] 登录凭据已保存到隔离席位，可返回账号中枢点击「刷新」查看额度。"
    break
  fi
  echo ""
  echo "[AI 账号中枢] 登录未完成（退出码 $rc），即使浏览器显示已登录，凭据也未写入。"
  echo "[AI 账号中枢] 失败详情已记录到 $raw_log，并会在账号中枢界面中显示。"
  verify_url="$(/usr/bin/python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1])).get("verify_url") or "")' "$result_json" 2>/dev/null || true)"
  if [ -t 0 ] && { [ -n "$verify_url" ] || grep -qi 'no plan found for this account' "$raw_log" 2>/dev/null; }; then
    echo ""
    if [ -n "$verify_url" ]; then
      echo "[AI 账号中枢] 检测到该 Google 账号首次开通个人 Antigravity 套餐，需先完成一次 Google 账号验证（手机号/身份核验）。"
      echo "[AI 账号中枢] 正在该席位的独立浏览器中自动打开 Google 验证页面："
      echo "  $verify_url"
      "${AGY_VERIFY_BROWSER_OPEN:-$SCRIPT_DIR/agy-login-browser/xdg-open}" "$verify_url" >/dev/null 2>&1 || true
    else
      echo "[AI 账号中枢] 该账号尚未激活 Antigravity 套餐，可启动独立隔离的 Antigravity 桌面端完成首次开通。"
    fi
    echo ""
    printf "完成验证后直接按【回车键】保存凭据（输入 a 回车可打开隔离桌面端完成首次开通，输入 q 回车取消）: "
    verify_ans=""
    if IFS= read -r verify_ans; then
      if [[ "$verify_ans" =~ ^[qQ]$ ]]; then
        login_finalized=1
        break
      fi
      if [[ "$verify_ans" =~ ^[aA]$ ]]; then
        app_bin="$(ls -1d "$REAL_HOME"/.local/opt/antigravity-app-*/antigravity 2>/dev/null | sort -V | tail -n 1 || true)"
        if [ -x "$app_bin" ]; then
          uid="$(id -u)"
          mkdir -p -m 700 "$home_dir/.config/Antigravity"
          echo "[AI 账号中枢] 正在启动本席位专属隔离 Antigravity 桌面端（不影响主账号客户端）..."
          setsid env \
            "XDG_RUNTIME_DIR=/run/user/$uid" \
            "$app_bin" \
              --user-data-dir="$home_dir/.config/Antigravity" \
              --password-store=basic \
              --proxy-server="$HTTPS_PROXY" \
            >"$home_dir/desktop-onboarding.log" 2>&1 </dev/null &
          printf "请在弹出的桌面端完成登录开通后，回到此终端按【回车键】同步凭据: "
          IFS= read -r _ || true
          if [ -f "$standalone_tok" ]; then
            mkdir -p -m 700 "$home_dir/.gemini/antigravity-cli"
            install -m 600 "$standalone_tok" "$cli_tok"
            if "$bin" login --status >"$raw_log" 2>&1; then
              rc=0
              write_login_state "done" 0
              login_finalized=1
              cleanup_login_chrome
              echo ""
              echo "[AI 账号中枢] 已从隔离桌面端同步登录凭据到本席位，可返回账号中枢查看额度！"
              break
            fi
          fi
        else
          echo "[AI 账号中枢] 未找到本机 Antigravity 桌面端（~/.local/opt/antigravity-app-*/antigravity）。"
        fi
      fi
      echo ""
      echo "[AI 账号中枢] 正在重新完成授权并写入凭据..."
      continue
    fi
  elif [ -t 0 ] && grep -qiE 'timed out|deadline exceeded|login cancelled|refused' "$raw_log" 2>/dev/null; then
    echo "[AI 账号中枢] 若刚刚因验证码耗时较长导致回调超时，隔离浏览器已保留当前登录态。"
    printf "输入 r 后按回车立即重试（免重输验证码），直接回车退出: "
    retry_ans=""
    if IFS= read -r retry_ans && [[ "$retry_ans" =~ ^[rR]$ ]]; then
      echo ""
      echo "[AI 账号中枢] 正在重新发起授权并复用该席位浏览器..."
      continue
    fi
  fi
  login_finalized=1
  break
done

exit "$rc"
