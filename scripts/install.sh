#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BIN_DIR="$HOME/.local/bin"
APP_DIR="$HOME/.local/share/applications"
ICON_BASE="$HOME/.local/share/icons/hicolor"

mkdir -p "$BIN_DIR" "$APP_DIR" "$HOME/.local/share/ai-account-hub" \
  "$ICON_BASE/48x48/apps" \
  "$ICON_BASE/64x64/apps" \
  "$ICON_BASE/128x128/apps" \
  "$ICON_BASE/256x256/apps" \
  "$ICON_BASE/scalable/apps"

# Build Claude-only IPv6 isolation preload shim if gcc is present
if [ -f "$PROJECT_DIR/scripts/claude_no_ipv6.c" ] && command -v gcc >/dev/null 2>&1; then
  gcc -shared -fPIC -O2 "$PROJECT_DIR/scripts/claude_no_ipv6.c" -o "$HOME/.local/share/ai-account-hub/libclaude_no_ipv6.so" -ldl
  chmod 0755 "$HOME/.local/share/ai-account-hub/libclaude_no_ipv6.so"
fi

# Build frontend if missing and npm is available
if [ ! -f "$PROJECT_DIR/web/dist/index.html" ] && command -v npm >/dev/null 2>&1; then
  (cd "$PROJECT_DIR/web" && npm ci --silent && npm run build)
fi

# Install launcher script + agu/agud scheduler wrappers
cat > "$BIN_DIR/ai-account-hub" <<EOF
#!/usr/bin/env bash
set -euo pipefail
export PATH="$HOME/.local/bin:$HOME/.nvm/versions/node/v22.21.0/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
export PYTHONPATH="$PROJECT_DIR\${PYTHONPATH:+:\$PYTHONPATH}"
exec /usr/bin/python3 -m hub.main "\$@"
EOF
chmod 0755 "$BIN_DIR/ai-account-hub"

cat > "$BIN_DIR/agu" <<EOF
#!/usr/bin/env bash
set -euo pipefail
export PYTHONPATH="$PROJECT_DIR\${PYTHONPATH:+:\$PYTHONPATH}"
exec /usr/bin/python3 -m hub.agy_scheduler "\$@"
EOF
chmod 0755 "$BIN_DIR/agu"

cat > "$BIN_DIR/agu-hook" <<EOF
#!/usr/bin/env bash
set -euo pipefail
export PYTHONPATH="$PROJECT_DIR\${PYTHONPATH:+:\$PYTHONPATH}"
exec /usr/bin/python3 -m hub.agy_handoff hook "\$@"
EOF
chmod 0755 "$BIN_DIR/agu-hook"

cat > "$BIN_DIR/agud" <<EOF
#!/usr/bin/env bash
set -euo pipefail
export PYTHONPATH="$PROJECT_DIR\${PYTHONPATH:+:\$PYTHONPATH}"
exec /usr/bin/python3 -m hub.agy_scheduler run --strategy concurrent_balance "\$@"
EOF
chmod 0755 "$BIN_DIR/agud"

cat > "$BIN_DIR/agu-app" <<EOF
#!/usr/bin/env bash
set -euo pipefail
export PATH="$HOME/.local/bin:$HOME/.nvm/versions/node/v22.21.0/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
export PYTHONPATH="$PROJECT_DIR\${PYTHONPATH:+:\$PYTHONPATH}"
exec /usr/bin/python3 -m hub.agy_scheduler app "\$@"
EOF
chmod 0755 "$BIN_DIR/agu-app"

# Install icons
cp "$PROJECT_DIR/assets/ai-account-hub-48.png" "$ICON_BASE/48x48/apps/ai-account-hub.png"
cp "$PROJECT_DIR/assets/ai-account-hub-64.png" "$ICON_BASE/64x64/apps/ai-account-hub.png"
cp "$PROJECT_DIR/assets/ai-account-hub-128.png" "$ICON_BASE/128x128/apps/ai-account-hub.png"
cp "$PROJECT_DIR/assets/ai-account-hub-256.png" "$ICON_BASE/256x256/apps/ai-account-hub.png"
cp "$PROJECT_DIR/assets/ai-account-hub.svg" "$ICON_BASE/scalable/apps/ai-account-hub.svg"

# Install system application menu .desktop entry
cat > "$APP_DIR/ai-account-hub.desktop" <<EOF
[Desktop Entry]
Type=Application
Version=1.0
Name=AI 账号中枢
Name[en]=AI Account Hub
GenericName=AI 账号与调度管理
Comment=统一管理 Claude、GPT / Codex 与 Antigravity 账号、额度与本地调度服务
Exec=$BIN_DIR/ai-account-hub
Icon=ai-account-hub
Terminal=false
Categories=Utility;Development;
Keywords=AI;Claude;GPT;Codex;Antigravity;CCAM;GCAM;Account;
StartupNotify=true
StartupWMClass=io.aurelis.AccountHub
EOF
chmod 0644 "$APP_DIR/ai-account-hub.desktop"

AGY_APP_ICON="$(ls -1d "$HOME"/.local/opt/antigravity-app-*/antigravity.png 2>/dev/null | sort -V | tail -n 1 || echo "ai-account-hub")"
cat > "$APP_DIR/antigravity-hub.desktop" <<EOF
[Desktop Entry]
Type=Application
Version=1.0
Name=Google Antigravity（账号中枢调度）
Name[en]=Google Antigravity (Account Hub)
GenericName=多账号调度 Antigravity 桌面端
Comment=按 AI 账号中枢当前策略自动挑选最高额度席位启动独立隔离 Antigravity 桌面端
Exec=$BIN_DIR/agu-app
Icon=$AGY_APP_ICON
Terminal=false
Categories=Development;
StartupNotify=true
EOF
chmod 0644 "$APP_DIR/antigravity-hub.desktop"

if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -f -t "$ICON_BASE" >/dev/null 2>&1 || true
fi
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "$APP_DIR" >/dev/null 2>&1 || true
fi

# Non-destructively register the Antigravity auto-switch Stop hook for all existing seats
PYTHONPATH="$PROJECT_DIR${PYTHONPATH:+:$PYTHONPATH}" /usr/bin/python3 -m hub.agy_handoff sync-hooks || true

echo "已安装 AI 账号中枢："
echo "  启动命令: $BIN_DIR/ai-account-hub"
echo "  应用菜单: $APP_DIR/ai-account-hub.desktop"
echo "  应用图标: $ICON_BASE/256x256/apps/ai-account-hub.png"
