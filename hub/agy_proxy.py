"""Read the desktop's loopback proxy before switching to an isolated AGY HOME."""

from pathlib import Path
import re


def desktop_proxy() -> str:
    desktop = Path.home() / ".local/share/applications/antigravity.desktop"
    try:
        text = desktop.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""
    match = re.search(r"^Exec=.*?\s--proxy-server=(https?://127\.0\.0\.1:(\d{1,5}))(?=\s|$)", text, re.M)
    return match[1] if match and 0 < int(match[2]) <= 65535 else ""


if __name__ == "__main__":
    print(desktop_proxy())
