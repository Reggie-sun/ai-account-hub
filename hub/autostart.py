"""XDG autostart management for Ubuntu desktop (~/.config/autostart)."""

from __future__ import annotations

import os
from pathlib import Path

from . import APP_ID, APP_NAME

AUTOSTART_DIR = Path.home() / ".config/autostart"
AUTOSTART_FILE = AUTOSTART_DIR / "ai-account-hub.desktop"
DEFAULT_LAUNCHER = Path.home() / ".local/bin/ai-account-hub"


def _desktop_content(launcher: Path, *, minimized: bool = False) -> str:
    exec_line = f'"{launcher}"' + (" --minimized" if minimized else "")
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Version=1.0\n"
        f"Name={APP_NAME}\n"
        "Name[en]=AI Account Hub\n"
        "Comment=统一管理 Claude、GPT / Codex 与 Antigravity 账号与调度服务\n"
        f"Exec={exec_line}\n"
        "Icon=ai-account-hub\n"
        "Terminal=false\n"
        "Categories=Utility;Development;\n"
        f"StartupWMClass={APP_ID}\n"
        "X-GNOME-Autostart-enabled=true\n"
    )


def get_autostart_status(path: Path | None = None) -> dict[str, object]:
    target = Path(path or AUTOSTART_FILE)
    if not target.exists():
        return {"enabled": False, "minimized": False, "path": str(target)}
    try:
        text = target.read_text(encoding="utf-8")
    except OSError:
        return {"enabled": False, "minimized": False, "path": str(target)}
    disabled = "X-GNOME-Autostart-enabled=false" in text or "Hidden=true" in text
    minimized = "--minimized" in text
    return {
        "enabled": not disabled,
        "minimized": minimized,
        "path": str(target),
    }


def set_autostart(
    enabled: bool,
    *,
    minimized: bool = False,
    path: Path | None = None,
    launcher: Path | None = None,
) -> dict[str, object]:
    target = Path(path or AUTOSTART_FILE)
    exe = Path(launcher or DEFAULT_LAUNCHER)
    if not enabled:
        target.unlink(missing_ok=True)
        return get_autostart_status(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(_desktop_content(exe, minimized=minimized), encoding="utf-8")
    try:
        os.chmod(target, 0o644)
    except OSError:
        pass
    return get_autostart_status(target)
