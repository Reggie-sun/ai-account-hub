# AI 账号中枢 (AI Account Hub)

面向 Ubuntu 桌面（GTK4 + Libadwaita + WebKitGTK 6.0 / Wayland & HiDPI）的多平台 AI 账号与调度统一桌面管理软件。

在一个桌面窗口中统一查看 **Claude**、**GPT / Codex** 与 **Antigravity** 的所有账号状态、5 小时/周剩余额度、实时出口 IP 与并发调度服务，避免记忆各种终端命令，同时严格保留各平台已有命令行与底层配置。

## 核心特性

- **原生 Ubuntu 桌面体验**：基于 GTK4 + Libadwaita (`Adw.Application`) + WebKitGTK 6.0，支持系统级单实例防多开、Wayland / HiDPI 适配、D-Bus 系统托盘（`StatusNotifierItem`）、关闭窗口最小化到托盘与可选 XDG 开机自启。
- **模块化平台适配层 (`hub/adapters/`)**：基于统一的 `PlatformAdapter` 契约，各平台后端、状态、服务启停与命令行彻底物理隔离，新增平台无需重构主程序。
  - **Claude (`ClaudeAdapter`)**：整合本机 `ccam` + `claude-unlimited` (CU `:4317`) 守护进程，只读回读账号额度、推荐账号、CU 策略切换与服务启停。
  - **GPT / Codex (`GptAdapter` + `gpt_bridge.py`)**：整合 `codex-account-pool` (`gcam` / `gu` / `gud` / Codex-LB `:24553`)，支持 `会话优先 (gu)`、`并发轮询 (gud)` 与 `固定单号` 切换，保留固定 IP 出口不变式。
  - **Antigravity (`AntigravityAdapter` + `agu` / `agud`)**：原生多账号隔离与并发调度引擎（`127.0.0.1:4319`），通过独立 HOME + `dbus-run-session` 隔离每个席位的 OAuth 登录态与环境，内置 `并发负载均衡 (agud)`、`优先级粘性轮换 (agu)`、`周剩余额度优先`、`固定单号` 4 种策略及模型权限过滤（`Hydrogen`-only 席位与全模型席位自动分流），新增登录时使用无痕/独立 Chrome 会话防止串号。
- **实时出口 IP 观测 (`hub/egress.py`)**：只读展示各平台及单账号实际出口 IP / 中转路由，并支持零模型额度消耗的 `/cdn-cgi/trace` 一键实测。
- **本地安全与隐私边界**：
  - 本地 HTTP + SSE 服务仅绑定 `127.0.0.1` 随机端口，启用 `Host` 校验与每次启动随机生成的 `X-Hub-Token` CSRF 保护。
  - 全部额度查询走只读接口，**不消耗任何模型额度**；**不读取或展示密码、OAuth 令牌、Cookie 或对话正文**；日志与邮箱支持脱敏显示。

## 目录结构

```text
hub/
  adapters/
    base.py          # 统一平台适配器抽象接口
    claude.py        # Claude (CCAM + CU) 适配器
    gpt.py           # GPT / Codex (GCAM / GU / GUD / Codex-LB) 适配器
    gpt_bridge.py    # Codex-LB UDS 安全只读/控制桥接脚本
    antigravity.py   # Antigravity 多账号隔离 + AGU 并发调度适配器
  agy_scheduler.py   # Antigravity 独立本地并发调度服务 (127.0.0.1:4319) & agu/agud CLI
  egress.py          # 本地代理/出口 IP 只读观测与公网 trace 实测
  desktop.py / tray.py / server.py / store.py / autostart.py / terminal.py
web/                 # React 19 + TypeScript + Tailwind CSS v4 + Vite 桌面前端
scripts/
  install.sh         # 构建并安装到 ~/.local/bin 与桌面应用菜单
  agy-profile.sh     # Antigravity 多账号隔离环境启动器
  agy-login-browser/ # 登录专用洁净浏览器垫片（防止默认浏览器串号）
tests/               # 离线单元测试与接口安全测试（零外网、零额度消耗）
```

## 快速安装与运行（Ubuntu 24.04）

### 系统依赖

```bash
sudo apt install -y python3-gi python3-gi-cairo gir1.2-gtk-4.0 gir1.2-adw-1 gir1.2-webkit-6.0
```

如需构建前端界面，还需 Node.js >= 20 与 `npm`。

### 构建、测试与安装

```bash
# 1. 构建前端
cd web && npm install && npm run build && cd ..

# 2. 运行全部单元测试（零外网、零额度消耗）
python3 -m unittest discover -s tests -v

# 3. 安装启动命令（ai-account-hub / agu / agud）、图标与系统应用菜单入口
bash scripts/install.sh

# 4. 启动桌面应用（或 --minimized 启动到系统托盘）
ai-account-hub
```

### Antigravity CLI 并发调度命令

启动应用并在「调度中心」开启 Antigravity 并发调度服务（AGU `:4319`）后，也可直接在任意终端使用：

```bash
# 按当前策略自动选择健康席位运行 agy
agu --model gemini-4-hydrogen-high -p "你的任务"

# 强制多席位并发负载均衡（同时开多个终端时自动错开席位）
agud
```

## 开源协议

[MIT License](LICENSE)

## Claude fixed egress

[重启后固定代理无法连接时的诊断、NetworkManager 修复与回滚](docs/claude-fixed-egress.md)
