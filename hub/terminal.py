"""Safe interactive terminal launcher for OAuth login & CLI sessions."""

from __future__ import annotations

import os
from pathlib import Path
import shlex
import shutil
import subprocess

BASE_PATH_ENTRIES = [
    str(Path.home() / ".local/bin"),
    str(Path.home() / ".nvm/versions/node/v22.21.0/bin"),
    "/usr/local/sbin",
    "/usr/local/bin",
    "/usr/sbin",
    "/usr/bin",
    "/sbin",
    "/bin",
]


def enriched_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = os.environ.copy()
    existing = env.get("PATH", "").split(":") if env.get("PATH") else []
    merged: list[str] = []
    for item in [*BASE_PATH_ENTRIES, *existing]:
        if item and item not in merged:
            merged.append(item)
    env["PATH"] = ":".join(merged)
    if extra:
        env.update(extra)
    return env


def launch_in_terminal(
    argv: list[str],
    *,
    title: str = "AI 账号中枢",
    hold_after: bool = True,
    cwd: Path | None = None,
) -> dict[str, object]:
    """Open an interactive terminal running `argv` safely without shell injection."""
    if not argv or not all(isinstance(a, str) for a in argv):
        raise ValueError("无效的终端命令参数")
    env = enriched_env()
    workdir = str(cwd or Path.home())

    if hold_after:
        quoted = shlex.join(argv)
        script = (
            f'printf "\\033[1m[%s]\\033[0m\\n\\n" {shlex.quote(title)}; '
            f"{quoted}; "
            'code=$?; '
            'echo ""; '
            'if [ $code -eq 0 ]; then '
            '  echo "操作已完成（退出码 0）。按回车键关闭窗口..."; '
            'else '
            '  echo "操作结束（退出码 $code）。按回车键关闭窗口..."; '
            'fi; '
            'read -r _'
        )
        inner = ["/bin/bash", "-lc", script]
    else:
        inner = argv

    if term := shutil.which("gnome-terminal"):
        cmd = [term, "--title", title, "--working-directory", workdir, "--", *inner]
    elif term := shutil.which("x-terminal-emulator"):
        cmd = [term, "-T", title, "-e", *inner]
    elif term := shutil.which("konsole"):
        cmd = [term, "--workdir", workdir, "-e", *inner]
    elif term := shutil.which("kitty"):
        cmd = [term, "--title", title, "--directory", workdir, *inner]
    elif term := shutil.which("xterm"):
        cmd = [term, "-T", title, "-e", *inner]
    else:
        raise RuntimeError("未检测到可用的系统终端程序（gnome-terminal / x-terminal-emulator）")

    subprocess.Popen(
        cmd,
        cwd=workdir,
        env=env,
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return {"launched": True, "title": title}
