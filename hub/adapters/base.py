"""Modular Platform Adapter contract & registry.

Adding a new AI platform (e.g. Antigravity, Gemini, Cursor) only requires
implementing `PlatformAdapter` and registering an instance in `AdapterRegistry`.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from ..models import LogEntry


class AdapterError(RuntimeError):
    """User-facing operational error returned cleanly to the desktop UI."""


class PlatformAdapter(ABC):
    """Unified interface implemented independently by each AI platform."""

    platform_id: str = ""
    display_name: str = ""
    brand_icon: str = ""
    brand_color: str = "#6B7280"
    status: str = "active"  # "active" | "planned"
    version: str = "1.0.0"
    description: str = ""

    def descriptor(self) -> dict[str, Any]:
        return {
            "id": self.platform_id,
            "name": self.display_name,
            "brand_icon": self.brand_icon,
            "brand_color": self.brand_color,
            "status": self.status,
            "version": self.version,
            "description": self.description,
            "capabilities": self.capabilities(),
        }

    @abstractmethod
    def capabilities(self) -> dict[str, bool]:
        """Declare supported backend capabilities honestly."""

    @abstractmethod
    def get_snapshot(self, *, force_refresh: bool = False, mask_emails: bool = True) -> dict[str, Any]:
        """Return accounts, scheduler state, service states, alerts, and summary."""

    def account_action(
        self, account_id: str, action: str, payload: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        raise AdapterError(f"平台 {self.display_name} 暂不支持账号操作：{action}")

    def platform_action(self, action: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        raise AdapterError(f"平台 {self.display_name} 暂不支持平台操作：{action}")

    def scheduler_action(self, action: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        raise AdapterError(f"平台 {self.display_name} 暂不支持调度操作：{action}")

    def service_action(self, action: str) -> dict[str, Any]:
        raise AdapterError(f"平台 {self.display_name} 暂不支持服务控制：{action}")

    def get_logs(self, limit: int = 80) -> list[LogEntry]:
        return []

    def run_diagnostics(self) -> dict[str, Any]:
        return {"platform": self.platform_id, "ok": True, "summary": "待接入", "lines": []}


class AdapterRegistry:
    """Ordered registry of modular platform adapters."""

    def __init__(self) -> None:
        self._adapters: dict[str, PlatformAdapter] = {}

    def register(self, adapter: PlatformAdapter) -> None:
        if not adapter.platform_id:
            raise ValueError("Adapter must define platform_id")
        self._adapters[adapter.platform_id] = adapter

    def get(self, platform_id: str) -> PlatformAdapter:
        adapter = self._adapters.get(platform_id)
        if adapter is None:
            raise AdapterError(f"未知的平台适配器：{platform_id}")
        return adapter

    def all(self) -> list[PlatformAdapter]:
        return list(self._adapters.values())

    def descriptors(self) -> list[dict[str, Any]]:
        return [adapter.descriptor() for adapter in self._adapters.values()]
