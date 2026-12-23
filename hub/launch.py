"""Single entry for self-use CLI sessions: every session gets its account from the hub.

Usage: ai-hub-launch <claude|codex|antigravity> [--dry-run] [-- original args]

- claude      -> `cu code --distribute` with a credential-free shared config dir; account management
                 subcommands (first argument) and a lone --version/--help keep `ccam run company2`.
- codex       -> `gud` (GCAM Codex-LB, per-session sticky, subagents may move).
- antigravity -> `agu` scheduler with the `session_sticky` strategy.

Exit codes: 64 bad usage, 69 hub backend unavailable, 75 no usable account,
78 pool config dir is unsafe. A failing backend or preflight check never falls back to a default account.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from urllib.parse import unquote, urlparse
from urllib.request import ProxyHandler, build_opener

EX_USAGE = 64
EX_UNAVAILABLE = 69
EX_TEMPFAIL = 75
EX_CONFIG = 78

HOME = Path.home()
POOL_CONFIG_DIR = HOME / ".local/share/ai-account-hub/claude-pool-config"
CCAM_ROOT = HOME / ".local/share/ccam"
MCP_SOURCE_PROFILE = "company2"
CLAUDE_DEFAULT_PROFILE = "company2"
CCAM_BIN = HOME / ".local/bin/ccam"
CLAUDE_WRAPPER = HOME / ".local/bin/claude"
# Set to this process's pid right before exec'ing cu. cu execs `claude` in the same process, so if that
# `claude` resolves back to the wrapper and re-enters ai-hub-launch, the pid matches: a recursion. A user
# nesting `claude` inside a pool session runs in a child process (different pid) and is allowed.
CU_LAUNCH_PID_ENV = "AI_HUB_CU_LAUNCH_PID"
# Variables `cu code` injects into the pool session; a passthrough command must not inherit them.
CU_INJECTED_ENV = ("CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY", "_CLAUDE_CODE_ASSUME_FIRST_PARTY_BASE_URL")
SKIP_PERMISSIONS_FLAG = "--dangerously-skip-permissions"
GUARD_CACHE_MAX_AGE = 30 * 60
DEFAULT_GROUP_ITEMS = (
    "agents",
    "CLAUDE.md",
    "commands",
    "file-history",
    "history.jsonl",
    "output-styles",
    "paste-cache",
    "plugins",
    "projects",
    "rules",
    "skills",
    "tasks",
)
OFFICIAL_GROUP_ITEMS = ("settings.json", "keybindings.json")
CU_PORT = 4317
CU_BASE_URL = f"http://127.0.0.1:{CU_PORT}"
CU_BIN_DIR_HINT = "~/tools/cu-bin"
CU_SERVICE = "claude-unlimited.service"
CU_CODE_OPTIONS = ("--port", "--profile", "--distribute", "--help")
CODEX_LB_PORT = 24553
CODEX_PROXY = HOME / ".local/share/codex-health/codex_proxy.py"
AGY_SCHED_PORT = 4319
AGY_REAL = HOME / ".local/bin/agy.real"  # official binary; ~/.local/bin/agy is the hub dispatcher
AGY_REGISTRY = HOME / ".local/share/ai-account-hub/antigravity_profiles.json"
AGY_NO_AUTO_UPDATE_ENV = "AGY_CLI_DISABLE_AUTO_UPDATE"  # only `agy update` may replace agy.real
AGY_STRATEGY = "session_sticky"
START_WAIT_SECONDS = 5.0

ESCAPES = {
    "claude": "CCAM_PROFILE=<账号> claude、ccam run <账号>、cu code --profile <账号>",
    "codex": "gcam <编号>、codex -p <配置>、CODEX_HOME=<目录> codex",
    "antigravity": "agu --account <账号ID>、agy-personal、agy-withaurelis",
}

# Codex: cases that keep the original codex_proxy path (gcamp/launch.py validate_args rejects them).
CODEX_PASSTHROUGH_SUBCOMMANDS = frozenset(
    {
        "login",
        "logout",
        "app-server",
        "update",
        "mcp",
        "mcp-server",
        "help",
        "completion",
        "remote-control",
        "queue",
        "agents",
        "delete",
        "archive",
        "unarchive",
        "migrate-rollouts",
        "migrate-nfs-db",
    }
)
CODEX_ROUTE_OPTIONS = frozenset(
    {"--daemon", "--profile", "--cloud", "--remote", "--remote-auth-token-env", "--oss", "--local-provider"}
)
CODEX_ROUTE_CONFIG_KEYS = frozenset(
    {"model_provider", "model_providers", "openai_base_url", "chatgpt_base_url", "cli_auth_credentials_store"}
)
CODEX_VALUE_OPTIONS = frozenset(
    {
        "-a", "--add-dir", "--ask-for-approval", "-c", "--cd", "--config", "--disable", "--enable",
        "--local-provider", "-m", "--model", "-p", "--profile", "--remote", "--remote-auth-token-env",
        "-s", "--sandbox", "-C", "-i", "--image",
    }
)
GCAM_PROVIDER_MARKER = 'model_provider="gcam"'
INFO_FLAGS = frozenset({"--version", "-V", "--help", "-h"})

# Claude / agy: only the FIRST argument may name a management subcommand (so `-p update` or
# `--model doctor` stay in the pool), and info flags only count when they are the sole argument.
CLAUDE_PASSTHROUGH_SUBCOMMANDS = frozenset(
    {
        "auth", "mcp", "plugin", "plugins", "update", "doctor", "config", "setup-token",
        "install", "uninstall", "migrate-installer", "serve",
    }
)
CLAUDE_INFO_ARGS = frozenset({"--version", "-v", "--help", "-h"})
# Account/info commands, seat-local configuration (mcp, plugin, conversations) and resident servers
# (server, acp, remote-control, mic-serve, agentview) keep the default seat: a pooled lease would
# pick an arbitrary seat for them, or hold one for the lifetime of a daemon.
AGY_PASSTHROUGH_SUBCOMMANDS = frozenset(
    {
        "login", "logout", "models", "usage", "update", "help", "install", "changelog",
        "acp", "agent", "agents", "agentview", "conversations", "mcp", "mic-serve", "plugin", "plugins",
        "remote-control", "server",
    }
)
AGY_INFO_ARGS = frozenset({"--help", "-h", "--version", "-v", "-V"})
# agy parses flags like Go's flag package: -name and --name are the same flag, so these hold bare names.
AGY_RESUME_OPTIONS = frozenset({"conversation", "r", "resume"})
AGY_CONTINUE_OPTIONS = frozenset({"c", "continue"})
AGY_VALUE_OPTIONS = frozenset(
    {
        "add-dir", "agent", "effort", "hub-port", "i", "input-format", "json-schema", "log-file",
        "mode", "model", "output-format", "p", "print", "print-timeout", "project", "prompt",
        "prompt-interactive", "settings", *AGY_RESUME_OPTIONS,
    }
)


class LaunchError(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


# --- shared helpers -------------------------------------------------------


def probe_tcp(port: int, timeout: float = 0.6) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


def ensure_service(port: int, service: str, wait: float = START_WAIT_SECONDS) -> bool:
    """Probe the backend; if down, try `systemctl --user start` once and wait up to `wait` seconds."""
    if probe_tcp(port):
        return True
    deadline = time.monotonic() + wait
    try:
        subprocess.run(
            ["systemctl", "--user", "start", "--no-block", service],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=wait,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    while time.monotonic() < deadline:
        if probe_tcp(port):
            return True
        time.sleep(0.2)
    return probe_tcp(port)


def unavailable(platform: str, what: str) -> LaunchError:
    return LaunchError(
        EX_UNAVAILABLE,
        f"AI 账号中枢后端不可用：{what}。已停止启动，不会改用默认账号。\n指定账号的入口仍可用：{ESCAPES[platform]}",
    )


def no_account(platform: str, what: str) -> LaunchError:
    return LaunchError(EX_TEMPFAIL, f"{what}。\n指定账号的入口仍可用：{ESCAPES[platform]}")


def _first_positional(args: list[str], value_options: frozenset[str] = frozenset()) -> str | None:
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--":
            return None
        if arg.startswith("-"):
            if arg in value_options:
                i += 1
            i += 1
            continue
        return arg
    return None


def _before_dashdash(args: list[str]) -> list[str]:
    return args[: args.index("--")] if "--" in args else list(args)


# --- Claude ---------------------------------------------------------------


def _atomic_write_json(path: Path, data: dict) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".hub-tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _credentials_error(root: Path) -> LaunchError:
    return LaunchError(
        EX_CONFIG,
        f"号池配置目录 {root} 出现了账号登录凭据（.credentials.json、oauthAccount 或 primaryApiKey），已停止启动。\n"
        "请把该凭据移出此目录后重试；登录账号请用指定账号的入口：" + ESCAPES["claude"],
    )


def ensure_pool_config_dir(root: Path | None = None, ccam_root: Path | None = None, *, write: bool = True) -> Path:
    """Build the credential-free CLAUDE_CONFIG_DIR shared by every pooled Claude session.

    write=False only validates (used by --dry-run); nothing on disk is created or changed.
    """
    root = Path(root or POOL_CONFIG_DIR)
    ccam = Path(ccam_root or CCAM_ROOT)
    state_path = root / ".claude.json"
    if os.path.lexists(root / ".credentials.json"):
        raise _credentials_error(root)
    state: object = {}
    if os.path.lexists(state_path):
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise LaunchError(
                EX_CONFIG,
                f"号池配置文件 {state_path} 无法读取或解析（{type(exc).__name__}），已停止启动，未改动该文件。\n"
                "请修复或移走它后重试。",
            ) from exc
        if not isinstance(state, dict):
            raise LaunchError(EX_CONFIG, f"号池配置文件 {state_path} 不是 JSON 对象，已停止启动，未改动该文件。")
    if "oauthAccount" in state or "primaryApiKey" in state:
        raise _credentials_error(root)
    if not write:
        return root

    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    links = [(name, ccam / "groups/default" / name) for name in DEFAULT_GROUP_ITEMS]
    links += [(name, ccam / "groups/official" / name) for name in OFFICIAL_GROUP_ITEMS]
    for name, src in links:
        dst = root / name
        if src.exists() and not os.path.lexists(dst):
            try:
                dst.symlink_to(src)
            except FileExistsError:
                pass  # a concurrent launch created it first
    try:
        source = json.loads((ccam / "profiles" / MCP_SOURCE_PROFILE / ".claude.json").read_text(encoding="utf-8"))
        mcp = source.get("mcpServers") if isinstance(source, dict) else None
    except (OSError, ValueError):
        mcp = None
    new_state = dict(state)
    new_state.setdefault("hasCompletedOnboarding", True)
    if isinstance(mcp, dict):
        new_state["mcpServers"] = mcp
    if new_state != state:
        _atomic_write_json(state_path, new_state)
    return root


def cu_conflicting_args(args: list[str]) -> list[str]:
    """Claude args that `cu code`'s own argparse would swallow (it uses parse_known_args)."""
    bad = []
    for arg in _before_dashdash(args):
        name = arg.split("=", 1)[0]
        if arg == "-h" or (name.startswith("--") and len(name) > 2 and any(o.startswith(name) for o in CU_CODE_OPTIONS)):
            bad.append(arg)
    return bad


def fetch_cu_profiles(port: int = CU_PORT) -> list[dict]:
    # Loopback only: never let an http_proxy in the environment carry this request.
    with build_opener(ProxyHandler({})).open(f"http://127.0.0.1:{port}/api/profiles", timeout=3) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    profiles = data.get("profiles") if isinstance(data, dict) else data
    return [p for p in profiles or [] if isinstance(p, dict)]


def healthy_cu_profiles(profiles: list[dict]) -> list[dict]:
    return [p for p in profiles if p.get("kind") == "oauth" and p.get("enabled") and p.get("state") == "eligible"]


# Run cu with its pre-exec banner on stderr so `claude -p` stdout stays clean for callers.
CU_STDOUT_SHIM = (
    "import os, sys\n"
    "saved = os.dup(1)\n"
    "os.dup2(2, 1)\n"
    "real_execvp = os.execvp\n"
    "def execvp(file, argv):\n"
    "    sys.stdout.flush()\n"
    "    os.dup2(saved, 1)\n"
    "    real_execvp(file, argv)\n"
    "os.execvp = execvp\n"
    "from claude_unlimited.cli import main\n"
    "sys.exit(main(sys.argv[1:]))\n"
)


def claude_env(base: dict[str, str], config_dir: Path) -> dict[str, str]:
    """Same hardened env as the hub GUI's cu-distribute launch (claude_guard.build_claude_env)."""
    from .claude_guard import build_claude_env  # lazy: claude_guard imports this module

    env = build_claude_env(mode="cu-distribute", base_env=base, pool_config_dir=config_dir)
    env.pop("CCAM_PROFILE", None)
    return env


# The CLI never uses WebRTC (a browser leak check), so it does not gate CLI pool launches.
CLI_IGNORED_GUARD_KEYS = frozenset({"WebRTC"})


def claude_guard_failures() -> list[str]:
    """Critical preflight failures (cached check, as the GUI guard), or [] when passing or disabled."""
    from .claude_guard import collect_guard_status
    from .store import HubStore

    store = HubStore()
    if not bool(store.get_settings().get("claude_guard_enabled", True)):
        return []
    status = collect_guard_status(live=False, store=store)
    if status["status"] != "fail":
        return []
    return [
        item
        for item in status["critical_failures"]
        if item.split(":", 1)[0].strip() not in CLI_IGNORED_GUARD_KEYS
    ]


def claude_guard_stale_note(now: float | None = None) -> str | None:
    """Hint (never a block) when the cached preflight result is older than 30 minutes."""
    from .claude_guard import SWITCHER_LAST_CHECK
    from .store import HubStore

    if not bool(HubStore().get_settings().get("claude_guard_enabled", True)):
        return None
    try:
        age = (time.time() if now is None else now) - SWITCHER_LAST_CHECK.stat().st_mtime
    except OSError:
        return None  # no cache: the guard falls back to its own generic checks
    if age <= GUARD_CACHE_MAX_AGE:
        return None
    return (
        f"[AI 账号中枢] 防封号前置检查用的是 {int(age // 60)} 分钟前的缓存结果（超过 30 分钟），"
        "建议在 AI 账号中枢重新检查一次。"
    )


def claude_passthrough_reason(args: list[str]) -> str | None:
    """Why this claude call keeps the original `ccam run` path, or None to use the pool.

    --dangerously-skip-permissions (added by the bash `claude` function / --yolo) is ignored here.
    """
    args = [a for a in args if a != SKIP_PERMISSIONS_FLAG]
    if args and args[0] in CLAUDE_PASSTHROUGH_SUBCOMMANDS:
        return f"子命令 {args[0]} 使用原默认身份"
    if len(args) == 1 and args[0] in CLAUDE_INFO_ARGS:
        return f"信息参数 {args[0]}"
    return None


def claude_launcher_loop(path: str) -> str | None:
    """Why `claude` on the pool PATH would re-enter ai-hub-launch (or is missing), else None."""
    found = shutil.which("claude", path=path)
    if not found:
        return "号池 PATH 中找不到 claude"
    real = os.path.realpath(found)
    if real == os.path.realpath(CLAUDE_WRAPPER):
        return f"号池 PATH 中的 claude 解析到了转交脚本 {CLAUDE_WRAPPER}"
    try:
        with open(real, "rb") as fh:
            head = fh.read(65536)
    except OSError:
        return f"无法读取号池 PATH 中的 claude（{real}）"
    if head.startswith(b"#!") and b"ai-hub-launch" in head:
        return f"号池 PATH 中的 claude（{real}）是会回到 ai-hub-launch 的转交脚本"
    return None


def plan_claude(args: list[str], env: dict[str, str], *, dry_run: bool, stdout_tty: bool) -> dict:
    passthrough = claude_passthrough_reason(args)
    if passthrough:
        profile = env.get("CCAM_PROFILE") or CLAUDE_DEFAULT_PROFILE
        native_env = dict(env)
        native_env.pop("CLAUDE_CONFIG_DIR", None)
        native_env.pop(CU_LAUNCH_PID_ENV, None)
        if native_env.get("ANTHROPIC_BASE_URL") == CU_BASE_URL:
            # Called from inside a pool session: drop the routing cu injected, keep the account's own login.
            for key in [k for k in native_env if k.startswith("ANTHROPIC_")]:
                native_env.pop(key)
            for key in CU_INJECTED_ENV:
                native_env.pop(key, None)
        native_args = [a for a in args if a != SKIP_PERMISSIONS_FLAG]
        return {
            "backend": f"原启动器 ccam run {profile}（原样放行）",
            "config_dir": "由 ccam 账号决定",
            "reason": passthrough,
            "argv": [str(CCAM_BIN), "run", profile, "--", *native_args],
            "env": native_env,
        }
    if env.get(CU_LAUNCH_PID_ENV) == str(os.getpid()):
        raise LaunchError(
            EX_UNAVAILABLE,
            "检测到启动递归：cu 启动的 claude 又回到了 ai-hub-launch（同一进程第二次进入），已停止。\n"
            f"请检查 {CU_BIN_DIR_HINT} 中的 claude 是否指向真实的 Claude Code 程序。",
        )
    base_url = env.get("ANTHROPIC_BASE_URL", "")
    if base_url and base_url != CU_BASE_URL:
        raise LaunchError(
            EX_USAGE,
            f"当前环境的 ANTHROPIC_BASE_URL 不是号池地址 {CU_BASE_URL}，号池入口不会清掉它改道。\n"
            f"请先 unset ANTHROPIC_BASE_URL，或改用指定账号的入口：{ESCAPES['claude']}",
        )
    bad = cu_conflicting_args(args)
    if bad:
        raise LaunchError(EX_USAGE, f"参数 {' '.join(bad)} 会被 cu 截获，号池入口不支持。请改用：{ESCAPES['claude']}")
    config_dir = ensure_pool_config_dir(write=not dry_run)
    up = probe_tcp(CU_PORT) if dry_run else ensure_service(CU_PORT, CU_SERVICE)
    if not up:
        if dry_run:
            return {
                "backend": f"Claude Unlimited 127.0.0.1:{CU_PORT}（未运行，正式启动时会尝试 systemctl --user start {CU_SERVICE}）",
                "config_dir": str(config_dir),
                "reason": "cu code --distribute：新会话分到在用最少的号，会话内固定，到阈值自动换号",
            }
        raise unavailable("claude", f"Claude Unlimited（127.0.0.1:{CU_PORT}）未运行，systemctl --user start {CU_SERVICE} 后 5 秒内仍未就绪")
    try:
        healthy = healthy_cu_profiles(fetch_cu_profiles())
    except (OSError, ValueError) as exc:
        raise unavailable("claude", f"无法读取 Claude Unlimited 账号状态（{type(exc).__name__}）") from exc
    if not healthy:
        raise no_account("claude", "Claude Unlimited 当前没有健康可用的账号（全部需重新登录、限流或已停用）")
    names = "、".join(str(p.get("name") or p.get("id")) for p in healthy)
    notices = []
    if len(healthy) == 1:
        notices.append(f"[AI 账号中枢] Claude 号池目前只有 1 个健康账号（{names}），主会话和子代理都会用它。")
    stale = claude_guard_stale_note()
    if stale:
        notices.append(stale)
    notice = "\n".join(notices) or None
    reason = "cu code --distribute：新会话分到在用最少的号，会话内固定，到阈值自动换号；子代理可分到其他号"
    if dry_run:
        return {
            "backend": f"Claude Unlimited 127.0.0.1:{CU_PORT}（健康账号 {len(healthy)} 个：{names}）",
            "config_dir": str(config_dir),
            "reason": reason + "；正式启动时按 claude_guard_enabled 先做防封号前置检查",
            "notice": notice,
        }
    failures = claude_guard_failures()
    if failures:
        raise LaunchError(
            EX_UNAVAILABLE,
            "防封号前置检查未通过，已停止启动，不会改用默认账号：\n  ✗ "
            + "\n  ✗ ".join(failures)
            + "\n请先恢复代理/TUN/DNS 后重试，或在 AI 账号中枢「调度中心」关闭前置拦截。",
        )
    claude_child_env = claude_env(env, config_dir)
    cu = shutil.which("cu", path=claude_child_env["PATH"])
    if not cu:
        raise unavailable("claude", "在 PATH 中找不到 cu（Claude Unlimited 命令）")
    loop = claude_launcher_loop(claude_child_env["PATH"])
    if loop:
        raise LaunchError(EX_UNAVAILABLE, f"{loop}，cu 会再次进入号池入口形成递归，已停止启动，不会改用默认账号。")
    claude_child_env[CU_LAUNCH_PID_ENV] = str(os.getpid())
    if stdout_tty:
        argv = [cu, "code", "--distribute", *args]
    else:
        cu_python = str(Path(cu).resolve().parent / "python3")
        argv = [cu_python, "-I", "-c", CU_STDOUT_SHIM, "code", "--distribute", *args]
    return {
        "backend": f"Claude Unlimited 127.0.0.1:{CU_PORT}（健康账号 {len(healthy)} 个：{names}）",
        "config_dir": str(config_dir),
        "reason": reason,
        "notice": notice,
        "argv": argv,
        "env": claude_child_env,
    }


# --- Codex ----------------------------------------------------------------


def codex_passthrough_reason(args: list[str], env: dict[str, str]) -> str | None:
    """Why this codex call must keep the original codex_proxy path, or None to use the pool."""
    if GCAM_PROVIDER_MARKER in args:
        return "GCAM 回调（防递归）"
    if env.get("CODEX_HOME"):
        return "已指定 CODEX_HOME"
    head = _first_positional(args, CODEX_VALUE_OPTIONS)
    if head in CODEX_PASSTHROUGH_SUBCOMMANDS:
        return f"子命令 {head} 使用原生账号或后台"
    pre = _before_dashdash(args)
    for i, arg in enumerate(pre):
        if arg in INFO_FLAGS:
            return f"信息参数 {arg}"
        if arg.startswith("-p") or arg.split("=", 1)[0] in CODEX_ROUTE_OPTIONS:
            return f"显式路由参数 {arg.split('=', 1)[0]}"
        if arg in ("-c", "--config"):
            value = pre[i + 1] if i + 1 < len(pre) else ""
        elif arg.startswith("--config="):
            value = arg[9:]
        elif arg.startswith("-c"):
            value = arg[2:].lstrip("=")
        else:
            continue
        key = value.split("=", 1)[0].split(".", 1)[0].strip(" \"'")
        if key in CODEX_ROUTE_CONFIG_KEYS:
            return f"显式覆盖 {key}"
    return None


def codex_usable_accounts() -> list[dict] | None:
    gcam = shutil.which("gcam") or str(HOME / ".local/bin/gcam")
    try:
        res = subprocess.run([gcam, "usage", "--json"], capture_output=True, text=True, timeout=10, check=False)
        accounts = json.loads(res.stdout).get("accounts") if res.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired, ValueError, AttributeError):
        return None
    if not isinstance(accounts, list):
        return None
    return [a for a in accounts if isinstance(a, dict) and a.get("status") in ("available", "unknown")]


def plan_codex(args: list[str], env: dict[str, str], *, dry_run: bool) -> dict:
    passthrough = codex_passthrough_reason(args, env)
    if passthrough:
        return {
            "backend": "原生 Codex（codex_proxy，原样放行）",
            "config_dir": env.get("CODEX_HOME") or str(HOME / ".codex"),
            "reason": passthrough,
            "argv": ["python3", str(CODEX_PROXY), *args],
            "env": dict(env),
        }
    usable = codex_usable_accounts()
    if usable is not None and not usable:
        raise no_account("codex", "GCAM 账号池当前没有可用账号（额度耗尽、限流、需重新登录或已停用）")
    notice = None
    if usable is not None and len(usable) == 1:
        notice = "[AI 账号中枢] Codex 号池目前只有 1 个可用账号，主会话和子代理都会用它。"
    lb = "运行中" if probe_tcp(CODEX_LB_PORT) else "未运行（gud 启动时自行拉起）"
    count = "未知" if usable is None else str(len(usable))
    return {
        "backend": f"GCAM Codex-LB 127.0.0.1:{CODEX_LB_PORT}（{lb}，可用账号 {count} 个）",
        "config_dir": str(HOME / ".codex"),
        "reason": "gud：按会话分配账号，会话内固定；子代理优先分到其他账号，快用尽自动换号",
        "notice": notice,
        "argv": [shutil.which("gud") or str(HOME / ".local/bin/gud"), *args],
        "env": dict(env),
    }


# --- Antigravity ----------------------------------------------------------


def agy_resume_request(args: list[str]) -> tuple[str, str | None] | None:
    """("conversation", id) for --conversation/-r/--resume, ("continue", None) for -c/--continue."""
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--" or not arg.startswith("-"):
            return None  # Go flag parsing stops at the first positional argument
        name, has_value, value = arg.partition("=")
        name = name[2:] if name.startswith("--") else name[1:]
        if name in AGY_RESUME_OPTIONS:
            if not has_value:
                value = args[i + 1] if i + 1 < len(args) else ""
            return ("conversation", value or None)
        if name in AGY_CONTINUE_OPTIONS and value.lower() not in ("false", "f", "0"):
            return ("continue", None)
        i += 2 if name in AGY_VALUE_OPTIONS and not has_value else 1
    return None


def agy_seat_homes(registry: Path | None = None) -> list[tuple[str, Path]]:
    """(seat id, HOME) for every registered Antigravity seat; the default seat uses the real HOME."""
    try:
        data = json.loads(Path(registry or AGY_REGISTRY).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    profiles = data.get("profiles") if isinstance(data, dict) else None
    seats = []
    for prof in profiles if isinstance(profiles, list) else []:
        if not isinstance(prof, dict) or not prof.get("id"):
            continue
        if prof.get("mode") == "default":
            seats.append((str(prof["id"]), HOME))
        elif prof.get("home_dir"):
            seats.append((str(prof["id"]), Path(str(prof["home_dir"]))))
    return seats


def _agy_cli_dir(home: Path) -> Path:
    return home / ".gemini/antigravity-cli"


def agy_conversation_seats(conversation_id: str, seats: list[tuple[str, Path]]) -> list[str]:
    """Seats whose HOME holds <HOME>/.gemini/antigravity-cli/conversations/<id>.db."""
    if not conversation_id or not all(ch.isalnum() or ch == "-" for ch in conversation_id):
        return []
    return [sid for sid, home in seats if (_agy_cli_dir(home) / "conversations" / f"{conversation_id}.db").is_file()]


def agy_continue_seat(cwd: str, seats: list[tuple[str, Path]]) -> str | None:
    """Seat holding the most recently modified conversation of this workspace.

    Source: each seat's own agy index <HOME>/.gemini/antigravity-cli/conversation_summaries.db
    (workspace_uris + last_modified_time, opened read-only). It covers print-mode runs too, which
    history.jsonl does not.
    """
    target = os.path.realpath(cwd)
    best: tuple[str, str] | None = None
    for sid, home in seats:
        db = _agy_cli_dir(home) / "conversation_summaries.db"
        if not db.is_file():
            continue
        try:
            conn = sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True, timeout=1)
            try:
                rows = conn.execute("SELECT workspace_uris, last_modified_time FROM conversation_summaries").fetchall()
            finally:
                conn.close()
        except sqlite3.Error:
            continue
        for uris, modified in rows:
            try:
                workspaces = json.loads(uris)
            except (TypeError, ValueError):
                continue
            hit = any(
                isinstance(uri, str)
                and uri.startswith("file://")
                and os.path.realpath(unquote(urlparse(uri).path)) == target
                for uri in (workspaces if isinstance(workspaces, list) else [])
            )
            # Same RFC 3339 UTC layout in every seat's index, so text order is time order.
            if hit and isinstance(modified, str) and (best is None or modified > best[0]):
                best = (modified, sid)
    return best[1] if best else None


def agy_pinned_seat(args: list[str], cwd: str, seats: list[tuple[str, Path]]) -> tuple[str | None, str]:
    """Seat a resumed/continued conversation must stay on: (seat or None when not a resume, reason)."""
    req = agy_resume_request(args)
    if req is None:
        return None, ""
    kind, conversation_id = req
    hint = "请用 agu --account <席位ID> -- <原参数> 指定席位（席位 ID 见 AI 账号中枢 Antigravity 页）。"
    if kind == "conversation":
        if not conversation_id:
            raise LaunchError(EX_USAGE, "恢复会话需要会话 ID（--conversation/-r/--resume <ID>）。\n" + hint)
        found = agy_conversation_seats(conversation_id, seats)
        if len(found) != 1:
            what = "在任何席位中都找不到" if not found else f"同时出现在多个席位（{'、'.join(found)}）"
            raise LaunchError(EX_USAGE, f"会话 {conversation_id} {what}，无法确定要恢复到哪个席位，已停止。\n" + hint)
        return found[0], f"恢复会话 {conversation_id}：固定到会话所在席位 {found[0]}"
    seat = agy_continue_seat(cwd, seats)
    if not seat:
        raise LaunchError(EX_USAGE, f"当前目录 {cwd} 在各席位的 agy 会话索引中都没有会话，无法确定 --continue 的席位，已停止。\n" + hint)
    return seat, f"继续当前目录最近的会话：固定到该目录最近修改会话所在的席位 {seat}（依据各席位 conversation_summaries.db）"


def agy_dispatcher_notice() -> str | None:
    from .agy_scheduler import agy_dispatcher_replaced

    if agy_dispatcher_replaced():
        return (
            "[AI 账号中枢] 警告：~/.local/bin/agy 不是转交脚本而是官方程序（可能被自动更新覆盖），"
            "直接运行 agy 会绕过中枢。请把它移到 ~/.local/bin/agy.real 并恢复转交脚本。"
        )
    return None


def agy_passthrough_reason(args: list[str], env: dict[str, str]) -> str | None:
    if any(k.startswith("AGY_LLM_GATEWAY_") for k in env):
        return "已设置 AGY_LLM_GATEWAY_*"
    if args and args[0] in AGY_PASSTHROUGH_SUBCOMMANDS:
        return f"子命令 {args[0]}"
    if len(args) == 1 and args[0] in AGY_INFO_ARGS:
        return f"信息参数 {args[0]}"
    return None


def agy_configured_strategy(registry: Path | None = None) -> str:
    """Read the active Antigravity strategy saved by AI Account Hub (default session_sticky)."""
    try:
        data = json.loads(Path(registry or AGY_REGISTRY).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return AGY_STRATEGY
    raw = str(data.get("strategy") or "").strip() if isinstance(data, dict) else ""
    return raw or AGY_STRATEGY


def plan_antigravity(args: list[str], env: dict[str, str], *, dry_run: bool) -> dict:
    notice = agy_dispatcher_notice()
    passthrough = agy_passthrough_reason(args, env)
    if passthrough:
        native_env = dict(env)
        if args and args[0] in {"login", "logout", "models", "usage"} and not any(
            key.startswith("AGY_LLM_GATEWAY_") for key in env
        ):
            from .agy_proxy import desktop_proxy

            proxy = desktop_proxy()
            if proxy:
                for key in ("HTTP_PROXY", "HTTPS_PROXY"):
                    if not (env.get(key) or env.get(key.lower())):
                        native_env[key] = native_env[key.lower()] = proxy
                if not (env.get("NO_PROXY") or env.get("no_proxy")):
                    native_env["NO_PROXY"] = native_env["no_proxy"] = "localhost,127.0.0.1,::1"
        if args and args[0] == "update":
            native_env.pop(AGY_NO_AUTO_UPDATE_ENV, None)  # an explicit update must be allowed to run
        else:
            native_env[AGY_NO_AUTO_UPDATE_ENV] = "1"
        return {
            "backend": "原生 agy（原样放行）",
            "config_dir": env.get("HOME", str(HOME)),
            "reason": passthrough,
            "notice": notice,
            "argv": [str(AGY_REAL), *args],
            "env": native_env,
        }
    seat, pin_reason = agy_pinned_seat(args, os.getcwd(), agy_seat_homes()) if agy_resume_request(args) else (None, "")
    state = "运行中" if probe_tcp(AGY_SCHED_PORT) else "未运行（启动时会尝试拉起一次）"
    if seat:
        return {
            "backend": f"Antigravity 调度 127.0.0.1:{AGY_SCHED_PORT}（{state}）",
            "config_dir": f"席位 {seat} 的目录",
            "reason": pin_reason,
            "notice": notice,
            "scheduler_args": ["run", "--auto-switch", "--account", seat, "--", *args],
        }
    strategy = agy_configured_strategy()
    return {
        "backend": f"Antigravity 调度 127.0.0.1:{AGY_SCHED_PORT}（{state}）",
        "config_dir": "由调度分配的席位目录决定",
        "reason": f"遵循账号中枢当前策略（{strategy}）：并发最少且优先高剩余额度席位，剩余低于 10% 的席位不分配",
        "notice": notice,
        "scheduler_args": ["run", "--", *args],
    }


# --- entry ----------------------------------------------------------------

USAGE = "用法：ai-hub-launch <claude|codex|antigravity> [--dry-run] [-- 原参数]"


def parse_cli(argv: list[str]) -> tuple[str, bool, list[str]]:
    head, rest = (argv[: argv.index("--")], argv[argv.index("--") + 1 :]) if "--" in argv else (argv, [])
    dry_run = "--dry-run" in head
    names = [a for a in head if a != "--dry-run"]
    if len(names) != 1 or names[0] not in ("claude", "codex", "antigravity"):
        raise LaunchError(EX_USAGE, USAGE)
    return names[0], dry_run, rest


def main(argv: list[str] | None = None) -> int:
    try:
        platform, dry_run, args = parse_cli(list(sys.argv[1:] if argv is None else argv))
        env = dict(os.environ)
        if platform == "claude":
            plan = plan_claude(args, env, dry_run=dry_run, stdout_tty=sys.stdout.isatty())
        elif platform == "codex":
            plan = plan_codex(args, env, dry_run=dry_run)
        else:
            plan = plan_antigravity(args, env, dry_run=dry_run)
    except LaunchError as exc:
        print(f"[AI 账号中枢] {exc}", file=sys.stderr)
        return exc.code
    except Exception as exc:  # noqa: BLE001 - an unexpected planning error must stop, not fall back
        print(f"[AI 账号中枢] 分配账号时出现意外错误（{type(exc).__name__}），已停止启动，不会改用默认账号。", file=sys.stderr)
        return EX_UNAVAILABLE

    if dry_run:
        print(f"平台：{platform}")
        print(f"后端：{plan['backend']}")
        print(f"配置目录：{plan['config_dir']}")
        print(f"判定原因：{plan['reason']}")
        if plan.get("notice"):
            print(f"提示：{plan['notice']}")
        return 0
    if plan.get("notice"):
        print(plan["notice"], file=sys.stderr)
    if "scheduler_args" in plan:
        try:
            from .agy_scheduler import main as agy_main

            return agy_main(plan["scheduler_args"])
        except Exception as exc:  # noqa: BLE001 - never fall back; report and stop
            print(f"[AI 账号中枢] Antigravity 调度异常（{type(exc).__name__}），已停止启动，不会改用默认席位。", file=sys.stderr)
            return EX_UNAVAILABLE
    sys.stdout.flush()
    sys.stderr.flush()
    try:
        os.execvpe(plan["argv"][0], plan["argv"], plan["env"])
    except OSError as exc:
        print(f"[AI 账号中枢] 无法启动 {plan['argv'][0]}（{type(exc).__name__}），已停止，不会改用默认账号。", file=sys.stderr)
        return EX_UNAVAILABLE
    return 0  # unreachable


if __name__ == "__main__":
    raise SystemExit(main())
