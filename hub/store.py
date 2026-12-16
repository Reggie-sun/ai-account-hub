"""Local private persistence for preferences, account notes, and sanitized audit logs."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
import threading
from typing import Any

from .models import LogEntry, sanitize_text

DEFAULT_DATA_DIR = Path.home() / ".local/share/ai-account-hub"

DEFAULT_SETTINGS: dict[str, Any] = {
    "theme": "dark",  # "dark" | "light" | "system"
    "density": "compact",  # "compact" | "comfortable"
    "mask_emails": True,
    "close_to_tray": True,
    "start_minimized": False,
    "refresh_interval_sec": 30,
    "gpt_dispatch_mode": "gu",  # "gu" | "gud" | "pinned"
    "gpt_pinned_slot": None,
    "claude_guard_enabled": True,
}

VALID_THEMES = {"dark", "light", "system"}
VALID_DENSITIES = {"compact", "comfortable"}
VALID_GPT_MODES = {"gu", "gud", "pinned"}
VALID_INTERVALS = {0, 15, 30, 60, 120}


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=path.parent,
        prefix=path.name + ".",
        suffix=".tmp",
        delete=False,
    ) as tmp:
        json.dump(payload, tmp, ensure_ascii=False, indent=2)
        tmp.write("\n")
        tmp.flush()
        os.fsync(tmp.fileno())
        tmp_path = Path(tmp.name)
    os.chmod(tmp_path, 0o600)
    os.replace(tmp_path, path)


class HubStore:
    """Thread-safe local state store for AI Account Hub (never holds credentials)."""

    def __init__(self, data_dir: Path | None = None) -> None:
        self.data_dir = Path(data_dir or DEFAULT_DATA_DIR)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.data_dir, 0o700)
        except OSError:
            pass
        self._lock = threading.Lock()
        self._settings_path = self.data_dir / "settings.json"
        self._notes_path = self.data_dir / "notes.json"
        self._audit_path = self.data_dir / "audit.jsonl"

    def get_settings(self) -> dict[str, Any]:
        with self._lock:
            merged = dict(DEFAULT_SETTINGS)
            if self._settings_path.exists():
                try:
                    raw = json.loads(self._settings_path.read_text(encoding="utf-8"))
                    if isinstance(raw, dict):
                        merged.update(raw)
                except (OSError, json.JSONDecodeError):
                    pass
            return merged

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(patch, dict):
            raise ValueError("设置数据格式无效")
        cleaned: dict[str, Any] = {}
        for key, value in patch.items():
            if key not in DEFAULT_SETTINGS:
                continue
            if key == "theme":
                if value not in VALID_THEMES:
                    raise ValueError("无效的主题模式")
                cleaned[key] = value
            elif key == "density":
                if value not in VALID_DENSITIES:
                    raise ValueError("无效的密度模式")
                cleaned[key] = value
            elif key in ("mask_emails", "close_to_tray", "start_minimized", "claude_guard_enabled"):
                cleaned[key] = bool(value)
            elif key == "refresh_interval_sec":
                iv = int(value)
                if iv not in VALID_INTERVALS:
                    raise ValueError("无效的自动刷新间隔")
                cleaned[key] = iv
            elif key == "gpt_dispatch_mode":
                if value not in VALID_GPT_MODES:
                    raise ValueError("无效的 GPT 调度模式")
                cleaned[key] = value
            elif key == "gpt_pinned_slot":
                if value is None or value == "":
                    cleaned[key] = None
                else:
                    slot_num = int(value)
                    if slot_num < 1:
                        raise ValueError("无效的槽位编号")
                    cleaned[key] = slot_num

        with self._lock:
            current = dict(DEFAULT_SETTINGS)
            if self._settings_path.exists():
                try:
                    raw = json.loads(self._settings_path.read_text(encoding="utf-8"))
                    if isinstance(raw, dict):
                        current.update(raw)
                except (OSError, json.JSONDecodeError):
                    pass
            current.update(cleaned)
            _atomic_write_json(self._settings_path, current)
            return current

    def get_notes(self) -> dict[str, str]:
        with self._lock:
            if not self._notes_path.exists():
                return {}
            try:
                raw = json.loads(self._notes_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    return {str(k): str(v) for k, v in raw.items()}
            except (OSError, json.JSONDecodeError):
                pass
            return {}

    def get_note(self, platform: str, key: str) -> str:
        return self.get_notes().get(f"{platform}:{key}", "")

    def set_note(self, platform: str, key: str, note: str) -> str:
        cleaned = sanitize_text(note, max_len=160)
        full_key = f"{platform}:{key}"
        with self._lock:
            notes = {}
            if self._notes_path.exists():
                try:
                    raw = json.loads(self._notes_path.read_text(encoding="utf-8"))
                    if isinstance(raw, dict):
                        notes = {str(k): str(v) for k, v in raw.items()}
                except (OSError, json.JSONDecodeError):
                    pass
            if cleaned:
                notes[full_key] = cleaned
            else:
                notes.pop(full_key, None)
            _atomic_write_json(self._notes_path, notes)
            return cleaned

    def record_audit(
        self,
        platform: str,
        message: str,
        *,
        level: str = "info",
        detail: str = "",
        account: str | None = None,
    ) -> LogEntry:
        entry = LogEntry(
            timestamp=datetime.now(timezone.utc).isoformat(),
            platform=platform,
            source="hub-audit",
            level=level if level in ("info", "warn", "error") else "info",
            message=sanitize_text(message, max_len=200),
            detail=sanitize_text(detail, max_len=320),
            account=sanitize_text(account, max_len=80) if account else None,
        )
        line = json.dumps(entry.to_dict(), ensure_ascii=False) + "\n"
        with self._lock:
            self._audit_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self._audit_path, "a", encoding="utf-8") as fh:
                fh.write(line)
            try:
                os.chmod(self._audit_path, 0o600)
            except OSError:
                pass
        return entry

    def read_audit_logs(self, limit: int = 120) -> list[LogEntry]:
        with self._lock:
            if not self._audit_path.exists():
                return []
            try:
                lines = self._audit_path.read_text(encoding="utf-8").splitlines()
            except OSError:
                return []
        entries: list[LogEntry] = []
        for raw in reversed(lines[-max(limit * 2, 200) :]):
            try:
                obj = json.loads(raw)
                entries.append(
                    LogEntry(
                        timestamp=str(obj.get("timestamp", "")),
                        platform=str(obj.get("platform", "system")),
                        source=str(obj.get("source", "hub-audit")),
                        level=str(obj.get("level", "info")),
                        message=str(obj.get("message", "")),
                        detail=str(obj.get("detail", "")),
                        account=obj.get("account"),
                    )
                )
            except (json.JSONDecodeError, TypeError):
                continue
            if len(entries) >= limit:
                break
        return entries
