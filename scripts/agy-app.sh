#!/usr/bin/env bash
set -euo pipefail

if [ $# -lt 1 ]; then
  echo "Usage: agy-app.sh <home_dir|default> [antigravity app args...]" >&2
  exit 2
fi

REAL_HOME="${HOME}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

mode="$1"
shift

app_bin="${AI_HUB_AGY_APP_BIN:-}"
if [ -z "$app_bin" ]; then
  app_bin="$(ls -1d "$REAL_HOME"/.local/opt/antigravity-app-*/antigravity 2>/dev/null | sort -V | tail -n 1 || true)"
fi
if [ -z "$app_bin" ] || [ ! -x "$app_bin" ]; then
  echo "未找到本机 Antigravity 桌面端（~/.local/opt/antigravity-app-*/antigravity），请先安装或设置 AI_HUB_AGY_APP_BIN。" >&2
  exit 127
fi

# Always clear gateway/API overrides so local Google OAuth sign-in is used cleanly.
unset AGY_LLM_GATEWAY_URL AGY_LLM_GATEWAY_API_KEY AGY_LLM_GATEWAY_HEADERS
unset AGY_LLM_GATEWAY_MODELS AGY_LLM_GATEWAY_WIRE_PROTOCOL AGY_LLM_GATEWAY_CA_CERT
unset GEMINI_API_KEY GOOGLE_API_KEY GOOGLE_APPLICATION_CREDENTIALS

# Resolve desktop loopback proxy against real HOME before switching HOME to an isolated seat.
desktop_proxy="$(/usr/bin/python3 -I "$SCRIPT_DIR/../hub/agy_proxy.py")"
default_proxy="${desktop_proxy:-http://127.0.0.1:17988}"
export HTTP_PROXY="${HTTP_PROXY:-${http_proxy:-$default_proxy}}"
export HTTPS_PROXY="${HTTPS_PROXY:-${https_proxy:-$default_proxy}}"
export http_proxy="${http_proxy:-$HTTP_PROXY}"
export https_proxy="${https_proxy:-$HTTPS_PROXY}"
export ALL_PROXY="${ALL_PROXY:-${all_proxy:-$HTTPS_PROXY}}"
export all_proxy="${all_proxy:-$ALL_PROXY}"
export NO_PROXY="${NO_PROXY:-${no_proxy:-localhost,127.0.0.1,::1}}"
export no_proxy="${no_proxy:-$NO_PROXY}"

uid="$(id -u)"
real_runtime_dir="${XDG_RUNTIME_DIR:-/run/user/$uid}"

if [ "$mode" = "default" ]; then
  setsid env \
    "XDG_RUNTIME_DIR=$real_runtime_dir" \
    "$app_bin" \
      --proxy-server="$HTTPS_PROXY" \
      "$@" \
    >"$REAL_HOME/.local/state/ai-account-hub-agy-app-default.log" 2>&1 </dev/null &
  echo "[AI 账号中枢] 已启动默认主账号 Antigravity 桌面端 (PID $!)" >&2
  exit 0
fi

home_dir="$mode"
mkdir -p -m 700 \
  "$home_dir" \
  "$home_dir/.config/Antigravity" \
  "$home_dir/.local/share" \
  "$home_dir/.cache" \
  "$home_dir/.local/state" \
  "$home_dir/.gemini/antigravity-cli"

# Bidirectional newest-wins OAuth token sync between CLI and Standalone Desktop App inside this seat only.
standalone_tok="$home_dir/.gemini/jetski-standalone-oauth-token-unified"
cli_tok="$home_dir/.gemini/antigravity-cli/antigravity-oauth-token-unified"
if [ -f "$cli_tok" ] && { [ ! -f "$standalone_tok" ] || [ "$cli_tok" -nt "$standalone_tok" ]; }; then
  install -m 600 "$cli_tok" "$standalone_tok"
elif [ -f "$standalone_tok" ] && { [ ! -f "$cli_tok" ] || [ "$standalone_tok" -nt "$cli_tok" ]; }; then
  install -m 600 "$standalone_tok" "$cli_tok"
fi

setsid env \
  "HOME=$home_dir" \
  "XDG_CONFIG_HOME=$home_dir/.config" \
  "XDG_DATA_HOME=$home_dir/.local/share" \
  "XDG_CACHE_HOME=$home_dir/.cache" \
  "XDG_STATE_HOME=$home_dir/.local/state" \
  "XDG_RUNTIME_DIR=$real_runtime_dir" \
  "AI_HUB_AGY_SEAT=1" \
  "$app_bin" \
    --user-data-dir="$home_dir/.config/Antigravity" \
    --password-store=basic \
    --proxy-server="$HTTPS_PROXY" \
    "$@" \
  >"$home_dir/desktop-app.log" 2>&1 </dev/null &

echo "[AI 账号中枢] 已启动隔离 Antigravity 桌面端 (PID $!, 目录: $home_dir)" >&2
exit 0
