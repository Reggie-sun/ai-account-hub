"""Unified data structures and formatting helpers shared by all platform adapters."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import re
from typing import Any


def parse_iso_time(value: str | int | float | None) -> datetime | None:
    """Parse an ISO-8601 string or Unix epoch seconds into an aware UTC datetime."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        if value <= 0 or value > 253402300799:
            return None
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (OSError, OverflowError, ValueError):
            return None
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    if dt.year < 2020:
        return None
    return dt.astimezone(timezone.utc)


def to_iso(value: str | int | float | datetime | None) -> str | None:
    if isinstance(value, datetime):
        dt = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat()
    dt = parse_iso_time(value)
    return dt.isoformat() if dt else None


def mask_email(email: str | None) -> str:
    """Return a privacy-preserving masked email/identifier."""
    if not email:
        return "—"
    if "@" not in email:
        if len(email) <= 3:
            return email[0] + "***"
        return "***" + email[-2:]
    local, domain = email.split("@", 1)
    if len(local) <= 2:
        masked_local = local[:1] + "***"
    elif len(local) <= 5:
        masked_local = local[:1] + "***" + local[-1:]
    else:
        masked_local = local[:2] + "***" + local[-2:]
    return f"{masked_local}@{domain}"


_SECRET_PATTERNS = re.compile(
    r"(sk-ant-[A-Za-z0-9_-]{8,}|sk-[A-Za-z0-9_-]{16,}|Bearer\s+[A-Za-z0-9._-]{12,}|eyJ[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{12,})",
    re.IGNORECASE,
)
_EMAIL_IN_TEXT = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")


def redact_emails_in_text(text: str | None) -> str:
    """Replace embedded email addresses with privacy-masked versions."""
    if not text:
        return ""
    return _EMAIL_IN_TEXT.sub(lambda m: mask_email(m.group(0)), str(text))


def sanitize_text(text: str | None, max_len: int = 320, *, redact_emails: bool = False) -> str:
    """Strip potential token/JWT patterns (and optionally emails) from any log or error display."""
    if not text:
        return ""
    cleaned = _SECRET_PATTERNS.sub("[已脱敏]", str(text))
    if redact_emails:
        cleaned = redact_emails_in_text(cleaned)
    cleaned = " ".join(cleaned.splitlines()).strip()
    if len(cleaned) > max_len:
        return cleaned[: max_len - 1] + "…"
    return cleaned


@dataclass
class QuotaWindow:
    remaining_percent: float | None = None
    used_percent: float | None = None
    resets_at: str | None = None
    window_minutes: int | None = None
    known: bool = False
    label: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class AccountRecord:
    platform: str
    id: str
    slot: int | None
    alias: str
    name: str
    note: str = ""
    email: str | None = None
    masked_email: str = "—"
    plan: str | None = None
    five_hour: QuotaWindow | None = None
    weekly: QuotaWindow | None = None
    scoped_windows: list[dict[str, Any]] = field(default_factory=list)
    credits_balance: float | None = None
    credits_supported: bool = False
    status: str = "unknown"
    status_label: str = "状态未知"
    error_reason: str | None = None
    is_current: bool = False
    in_scheduler: bool | None = None
    enabled: bool = True
    paused: bool = False
    priority: int | None = None
    active_sessions: int = 0
    burn_rate_tps: float | None = None
    eta_minutes: float | None = None
    last_used_at: str | None = None
    updated_at: str | None = None
    capabilities: dict[str, bool] = field(default_factory=dict)
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self, *, mask_emails: bool = True) -> dict[str, Any]:
        data = asdict(self)
        data["display_email"] = self.masked_email if mask_emails else (self.email or self.masked_email)
        # Never leak raw email unnecessarily when masking is requested
        if mask_emails:
            data["email"] = None
        return data


@dataclass
class ServiceState:
    id: str
    name: str
    platform: str
    managed_by_hub: bool
    installed: bool
    running: bool
    pid: int | None = None
    endpoint: str | None = None
    port: int | None = None
    uptime_seconds: float | None = None
    memory_mb: float | None = None
    version: str | None = None
    detail: str = ""
    can_control: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class AlertItem:
    id: str
    platform: str
    severity: str  # "error" | "warn" | "info"
    title: str
    detail: str
    account_id: str | None = None
    account_name: str | None = None
    timestamp: str | None = None
    action_label: str | None = None
    action_type: str | None = None  # "reauth" | "start_service" | "open_account"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class LogEntry:
    timestamp: str
    platform: str
    source: str
    level: str  # "info" | "warn" | "error"
    message: str
    detail: str = ""
    account: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
