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
export HOME="$home_dir"
export XDG_CONFIG_HOME="$home_dir/.config"
export XDG_DATA_HOME="$home_dir/.local/share"
export XDG_CACHE_HOME="$home_dir/.cache"
export XDG_STATE_HOME="$home_dir/.local/state"
export XDG_RUNTIME_DIR="$home_dir/run"

# Sign-in only: force a clean, cookie-free browser window so the right Google
# account is chosen (never silently reuse the personal account already logged in).
if [ "${1:-}" = "login" ]; then
  export PATH="$SCRIPT_DIR/agy-login-browser:$PATH"
fi

dbus_pid=""
cleanup_dbus() {
  if [ -n "$dbus_pid" ]; then
    kill "$dbus_pid" 2>/dev/null || true
  fi
}
trap cleanup_dbus EXIT INT TERM

if command -v dbus-daemon >/dev/null 2>&1; then
  exec 3< <(/usr/bin/dbus-daemon --session --nopidfile --nofork --print-address=1)
  dbus_pid=$!
  if IFS= read -r -t 2 addr <&3 && [ -n "$addr" ]; then
    export DBUS_SESSION_BUS_ADDRESS="$addr"
  fi
  exec 3<&-
fi

"$bin" "$@"
