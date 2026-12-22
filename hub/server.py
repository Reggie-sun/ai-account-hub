"""Loopback-only HTTP + SSE API server for AI Account Hub."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import queue
import re
import secrets
import threading
import time
from typing import Any
from urllib.parse import parse_qs, urlparse

from . import APP_ID, APP_NAME, APP_VERSION
from .adapters import (
    AdapterError,
    AdapterRegistry,
    AntigravityAdapter,
    ClaudeAdapter,
    GptAdapter,
)
from .autostart import get_autostart_status, set_autostart
from .egress import annotate_account_egress, collect_network_state, merge_probe_into_network, open_fixed_ip_panel, probe_live_ips
from .models import redact_emails_in_text, sanitize_text
from .store import HubStore

PROJECT_ROOT = Path(__file__).resolve().parent.parent
WEB_DIST_DIR = PROJECT_ROOT / "web/dist"
ALLOWED_HOSTS = {"127.0.0.1", "localhost"}


class HubController:
    """Coordinates adapters, cached snapshots, SSE subscribers, and settings."""

    def __init__(
        self,
        store: HubStore | None = None,
        registry: AdapterRegistry | None = None,
        *,
        on_snapshot: Any = None,
        on_settings_changed: Any = None,
    ) -> None:
        self.store = store or HubStore()
        if registry is None:
            registry = AdapterRegistry()
            registry.register(ClaudeAdapter(self.store))
            registry.register(GptAdapter(self.store))
            registry.register(AntigravityAdapter(self.store))
        self.registry = registry
        self._on_snapshot = on_snapshot
        self._on_settings_changed = on_settings_changed
        self._lock = threading.Lock()
        self._refresh_lock = threading.Lock()
        self._snapshot: dict[str, Any] | None = None
        self._refreshing = False
        self._listeners: list[queue.Queue[bytes]] = []
        self._listeners_lock = threading.Lock()
        self._last_ip_probe: dict[str, Any] | None = None
        self._stop_event = threading.Event()
        self._poll_thread: threading.Thread | None = None
        self._initial_probe_started = False

    def start_polling(self) -> None:
        if self._poll_thread and self._poll_thread.is_alive():
            return
        self._stop_event.clear()
        self._poll_thread = threading.Thread(target=self._poll_loop, daemon=True, name="hub-poller")
        self._poll_thread.start()
        if not self._initial_probe_started:
            self._initial_probe_started = True
            threading.Thread(target=self._run_initial_ip_probe, daemon=True, name="hub-ip-probe").start()

    def _run_initial_ip_probe(self) -> None:
        """One-shot non-blocking read-only public trace on startup (zero credentials/quota)."""
        try:
            probe = probe_live_ips()
            if not self._stop_event.is_set():
                self._last_ip_probe = probe
                self.refresh(force_refresh=False)
        except Exception:
            pass

    def stop_polling(self) -> None:
        self._stop_event.set()

    def _poll_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.refresh(force_refresh=False)
            except Exception:
                pass
            interval = int(self.store.get_settings().get("refresh_interval_sec") or 30)
            wait_sec = interval if interval > 0 else 60
            # Sleep in 1s chunks so stop_event and setting changes take effect promptly
            waited = 0
            while waited < wait_sec and not self._stop_event.is_set():
                time.sleep(1)
                waited += 1
                cur_interval = int(self.store.get_settings().get("refresh_interval_sec") or 30)
                if cur_interval == 0:
                    # Manual mode: wait until user switches back or forces refresh
                    while int(self.store.get_settings().get("refresh_interval_sec") or 0) == 0 and not self._stop_event.is_set():
                        time.sleep(1)
                    break

    def build_snapshot(self, *, force_refresh: bool = False) -> dict[str, Any]:
        settings = self.store.get_settings()
        mask = bool(settings.get("mask_emails", True))
        adapters = self.registry.all()

        platforms: dict[str, Any] = {}
        with ThreadPoolExecutor(max_workers=max(len(adapters), 1)) as pool:
            futs = {
                a.platform_id: pool.submit(a.get_snapshot, force_refresh=force_refresh, mask_emails=mask)
                for a in adapters
            }
            for pid, fut in futs.items():
                try:
                    platforms[pid] = fut.result(timeout=45)
                except Exception as exc:
                    adapter = self.registry.get(pid)
                    platforms[pid] = {
                        "platform": adapter.descriptor(),
                        "accounts": [],
                        "services": [],
                        "scheduler": {"platform": pid, "service": None, "strategies": [], "notes": []},
                        "alerts": [
                            {
                                "id": f"{pid}-snap-error",
                                "platform": pid,
                                "severity": "error",
                                "title": f"{adapter.display_name} 状态读取失败",
                                "detail": sanitize_text(str(exc)),
                            }
                        ],
                        "summary": {
                            "total": 0,
                            "available": 0,
                            "in_scheduler": 0,
                            "current_account": None,
                            "active_sessions": 0,
                            "last_used_at": None,
                            "service_running": False,
                        },
                        "error": sanitize_text(str(exc)),
                    }

        all_accounts = []
        all_services = []
        all_alerts = []
        last_call_candidates: list[str] = []

        for pid in [a.platform_id for a in adapters]:
            pdata = platforms[pid]
            all_accounts.extend(pdata.get("accounts") or [])
            all_services.extend(pdata.get("services") or [])
            all_alerts.extend(pdata.get("alerts") or [])
            lu = (pdata.get("summary") or {}).get("last_used_at")
            if lu:
                last_call_candidates.append(str(lu))

        managed_services = [s for s in all_services if s.get("managed_by_hub")]
        running_managed = [s for s in managed_services if s.get("running")]
        running_all = [s for s in all_services if s.get("running")]

        overview = {
            "total_accounts": len(all_accounts),
            "available_accounts": sum(1 for a in all_accounts if a.get("status") in ("available", "warning")),
            "running_services": len(running_all),
            "running_managed_services": len(running_managed),
            "total_managed_services": len(managed_services),
            "active_sessions": sum(int(a.get("active_sessions") or 0) for a in all_accounts),
            "last_used_at": max(last_call_candidates) if last_call_candidates else None,
            "error_count": sum(1 for al in all_alerts if al.get("severity") == "error"),
            "warn_count": sum(1 for al in all_alerts if al.get("severity") == "warn"),
        }

        network = collect_network_state()
        merge_probe_into_network(network, self._last_ip_probe)
        for pid, pdata in platforms.items():
            pdata["egress"] = (network.get("platforms") or {}).get(pid)
        annotate_account_egress(platforms, network)

        return {
            "app": {"id": APP_ID, "name": APP_NAME, "version": APP_VERSION},
            "polled_at": datetime.now(timezone.utc).isoformat(),
            "overview": overview,
            "network": network,
            "adapters": self.registry.descriptors(),
            "platforms": platforms,
            "services": all_services,
            "alerts": all_alerts,
            "settings": settings,
            "autostart": get_autostart_status(),
        }

    def get_snapshot(self) -> dict[str, Any]:
        with self._lock:
            snap = self._snapshot
        if snap is None:
            return self.refresh(force_refresh=False)
        return snap

    def refresh(self, *, force_refresh: bool = False) -> dict[str, Any]:
        with self._refresh_lock:
            snap = self.build_snapshot(force_refresh=force_refresh)
            with self._lock:
                self._snapshot = snap
        self._broadcast(snap)
        if self._on_snapshot:
            try:
                self._on_snapshot(snap)
            except Exception:
                pass
        return snap

    def _broadcast(self, snap: dict[str, Any]) -> None:
        payload = json.dumps(snap, ensure_ascii=False).encode("utf-8")
        with self._listeners_lock:
            dead = []
            for q in self._listeners:
                try:
                    if q.full():
                        q.get_nowait()
                    q.put_nowait(payload)
                except Exception:
                    dead.append(q)
            for q in dead:
                if q in self._listeners:
                    self._listeners.remove(q)

    def subscribe(self) -> queue.Queue[bytes]:
        q: queue.Queue[bytes] = queue.Queue(maxsize=4)
        with self._listeners_lock:
            self._listeners.append(q)
        return q

    def unsubscribe(self, q: queue.Queue[bytes]) -> None:
        with self._listeners_lock:
            if q in self._listeners:
                self._listeners.remove(q)

    def stop_all_managed_services(self) -> dict[str, Any]:
        """Stop ONLY services explicitly managed by AI Account Hub (never external services)."""
        results: list[dict[str, Any]] = []
        any_failed = False
        for adapter in self.registry.all():
            if adapter.status != "active":
                continue
            snap = adapter.get_snapshot(force_refresh=False)
            managed_running = [
                s for s in (snap.get("services") or []) if s.get("managed_by_hub") and s.get("running")
            ]
            if not managed_running:
                results.append(
                    {
                        "platform": adapter.platform_id,
                        "name": adapter.display_name,
                        "ok": True,
                        "message": "服务原本未运行",
                    }
                )
                continue
            try:
                res = adapter.service_action("stop")
                results.append(
                    {
                        "platform": adapter.platform_id,
                        "name": adapter.display_name,
                        "ok": True,
                        "message": res.get("message", "已停止"),
                    }
                )
            except AdapterError as exc:
                any_failed = True
                results.append(
                    {
                        "platform": adapter.platform_id,
                        "name": adapter.display_name,
                        "ok": False,
                        "message": str(exc),
                    }
                )

        self.store.record_audit(
            "system",
            "执行一键停止全部本软件管理的调度服务",
            level="warn" if not any_failed else "error",
            detail="; ".join(f"{r['name']}: {r['message']}" for r in results),
        )
        fresh = self.refresh(force_refresh=False)
        return {
            "ok": not any_failed,
            "results": results,
            "message": "已停止全部受管调度服务。" if not any_failed else "部分服务未能停止，请查看详细提示。",
            "snapshot": fresh,
        }

    def get_logs(
        self,
        *,
        platform: str | None = None,
        level: str | None = None,
        query: str | None = None,
        limit: int = 120,
    ) -> list[dict[str, Any]]:
        entries = []
        if not platform or platform in ("all", "system"):
            entries.extend(self.store.read_audit_logs(limit=limit))
        for adapter in self.registry.all():
            if platform and platform not in ("all", adapter.platform_id):
                continue
            try:
                entries.extend(adapter.get_logs(limit=limit))
            except Exception:
                continue

        q_low = (query or "").strip().lower()
        filtered = []
        for entry in entries:
            if platform and platform not in ("all", "") and entry.platform != platform:
                continue
            if level and level not in ("all", "") and entry.level != level:
                continue
            if q_low:
                hay = f"{entry.message} {entry.detail} {entry.account or ''} {entry.source}".lower()
                if q_low not in hay:
                    continue
            filtered.append(entry)

        filtered.sort(key=lambda e: e.timestamp or "", reverse=True)
        mask_emails = bool(self.store.get_settings().get("mask_emails", True))
        out = []
        for entry in filtered[:limit]:
            row = entry.to_dict()
            if mask_emails:
                row["message"] = redact_emails_in_text(row.get("message"))
                row["detail"] = redact_emails_in_text(row.get("detail"))
                if row.get("account"):
                    row["account"] = redact_emails_in_text(row.get("account"))
            out.append(row)
        return out

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        autostart_req = patch.pop("autostart_enabled", None)
        settings = self.store.update_settings(patch)
        if autostart_req is not None or "start_minimized" in patch:
            current_auto = get_autostart_status()
            target_enabled = bool(autostart_req) if autostart_req is not None else bool(current_auto["enabled"])
            set_autostart(target_enabled, minimized=bool(settings.get("start_minimized", False)))
        self.store.record_audit("system", "更新系统设置")
        if self._on_settings_changed:
            try:
                self._on_settings_changed(settings)
            except Exception:
                pass
        fresh = self.refresh(force_refresh=False)
        return {"ok": True, "settings": settings, "autostart": get_autostart_status(), "snapshot": fresh}


def _load_or_create_session_token(data_dir: Path) -> str:
    """Persist a 0600 loopback CSRF token so service restarts don't break open WebViews."""
    token_path = data_dir / "session_token"
    try:
        if token_path.is_file():
            existing = token_path.read_text(encoding="utf-8").strip()
            if re.fullmatch(r"[A-Za-z0-9_-]{24,128}", existing):
                try:
                    os.chmod(token_path, 0o600)
                except OSError:
                    pass
                return existing
    except OSError:
        pass

    fresh = secrets.token_urlsafe(32)
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        tmp = token_path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(fresh + "\n")
        tmp.replace(token_path)
    except OSError:
        pass
    return fresh


class HubHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        controller: HubController,
        *,
        static_dir: Path | None = None,
        token: str | None = None,
        ui_callback: Any = None,
    ) -> None:
        host = server_address[0]
        if host not in ("127.0.0.1", "::1", "localhost"):
            raise ValueError(f"安全限制：仅允许绑定本机回环地址，拒绝 {host!r}")
        self.controller = controller
        self.static_dir = Path(static_dir or WEB_DIST_DIR)
        self.token = token or _load_or_create_session_token(controller.store.data_dir)
        self.ui_callback = ui_callback
        super().__init__(server_address, HubRequestHandler)

    def handle_error(self, request: Any, client_address: Any) -> None:
        # Silently ignore normal SSE client disconnects
        return


class HubRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: HubHTTPServer  # type: ignore[assignment]

    def log_message(self, fmt: str, *args: Any) -> None:
        return

    def _valid_host(self) -> bool:
        host = (self.headers.get("Host") or "").split(":", 1)[0]
        return host in ALLOWED_HOSTS

    def _valid_token(self) -> bool:
        presented = self.headers.get("X-Hub-Token") or ""
        return secrets.compare_digest(presented, self.server.token)

    def _send_headers_common(self) -> None:
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")

    def _send_json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._send_headers_common()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        if length > 1_000_000:
            raise ValueError("请求体过大")
        raw = self.rfile.read(length)
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("JSON 请求体必须为对象")
        return data

    def _serve_static(self, req_path: str) -> None:
        dist = self.server.static_dir
        clean = req_path.lstrip("/")
        target = (dist / clean).resolve() if clean else (dist / "index.html").resolve()
        try:
            target.relative_to(dist.resolve())
        except ValueError:
            self._send_json(403, {"error": "forbidden"})
            return

        if not target.is_file():
            # SPA fallback for client routes
            target = (dist / "index.html").resolve()
        if not target.is_file():
            self._send_json(503, {"error": "frontend_not_built", "message": "前端资源尚未构建，请先运行 npm run build。"})
            return

        if target.name == "index.html":
            html = target.read_text(encoding="utf-8")
            meta_tag = f'<meta name="hub-token" content="{self.server.token}" />'
            if "<!--HUB_TOKEN-->" in html:
                html = html.replace("<!--HUB_TOKEN-->", meta_tag, 1)
            else:
                html = html.replace("</head>", f"  {meta_tag}\n  </head>", 1)
            body = html.encode("utf-8")
            mime = "text/html; charset=utf-8"
        else:
            body = target.read_bytes()
            guessed, _ = mimetypes.guess_type(str(target))
            mime = guessed or "application/octet-stream"
            if mime.startswith("text/") or mime in ("application/javascript", "image/svg+xml"):
                mime += "; charset=utf-8"

        self.send_response(200)
        self._send_headers_common()
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        if not self._valid_host():
            self._send_json(403, {"error": "invalid_host"})
            return
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/api/health":
            self._send_json(200, {"status": "ok", "version": APP_VERSION})
            return

        if path == "/api/snapshot":
            self._send_json(200, self.server.controller.get_snapshot())
            return

        if path == "/api/settings":
            self._send_json(
                200,
                {
                    "settings": self.server.controller.store.get_settings(),
                    "autostart": get_autostart_status(),
                },
            )
            return

        if path == "/api/logs":
            qs = parse_qs(parsed.query)
            platform = qs.get("platform", [None])[0]
            level = qs.get("level", [None])[0]
            q = qs.get("q", [None])[0]
            try:
                limit = min(max(int(qs.get("limit", ["120"])[0]), 1), 400)
            except ValueError:
                limit = 120
            logs = self.server.controller.get_logs(platform=platform, level=level, query=q, limit=limit)
            self._send_json(200, {"logs": logs})
            return

        if path == "/api/events":
            self.close_connection = False
            self.send_response(200)
            self._send_headers_common()
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Connection", "keep-alive")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()

            def send_chunk(data: bytes) -> None:
                self.wfile.write(f"{len(data):x}\r\n".encode("ascii") + data + b"\r\n")
                self.wfile.flush()

            sub = self.server.controller.subscribe()
            try:
                initial = json.dumps(self.server.controller.get_snapshot(), ensure_ascii=False).encode("utf-8")
                send_chunk(b"data: " + initial + b"\n\n")
                while True:
                    try:
                        payload = sub.get(timeout=15)
                        send_chunk(b"data: " + payload + b"\n\n")
                    except queue.Empty:
                        send_chunk(b": ping\n\n")
            except (BrokenPipeError, ConnectionResetError, TimeoutError, OSError):
                pass
            finally:
                self.server.controller.unsubscribe(sub)
            return

        if path.startswith("/api/"):
            self._send_json(404, {"error": "not_found"})
            return

        self._serve_static(path)

    def do_POST(self) -> None:  # noqa: N802
        if not self._valid_host():
            self._send_json(403, {"error": "invalid_host"})
            return
        if not self._valid_token():
            self._send_json(403, {"error": "invalid_token", "message": "本地会话令牌校验失败，请刷新界面。"})
            return

        path = urlparse(self.path).path
        try:
            body = self._read_json()
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json(400, {"error": "bad_request", "message": str(exc)})
            return

        try:
            if path == "/api/refresh":
                snap = self.server.controller.refresh(force_refresh=bool(body.get("force", True)))
                self._send_json(200, {"ok": True, "snapshot": snap})
                return

            if path == "/api/services/stop-all":
                res = self.server.controller.stop_all_managed_services()
                self._send_json(200 if res["ok"] else 207, res)
                return

            if path == "/api/network/probe":
                probe = probe_live_ips()
                self.server.controller._last_ip_probe = probe
                self.server.controller.store.record_audit("system", "执行只读出口 IP 实测")
                snap = self.server.controller.refresh(force_refresh=False)
                self._send_json(200, {"ok": True, "message": "已完成各平台出口 IP 实测。", "probe": probe, "snapshot": snap})
                return

            if path == "/api/network/open-panel":
                res = open_fixed_ip_panel()
                self.server.controller.store.record_audit("system", "打开本机固定 IP 管理面板")
                self._send_json(200, res)
                return

            if path == "/api/window/minimize-to-tray":
                if self.server.ui_callback:
                    self.server.ui_callback("hide")
                self._send_json(200, {"ok": True})
                return

            if path == "/api/window/quit":
                if self.server.ui_callback:
                    self.server.ui_callback("quit")
                self._send_json(200, {"ok": True})
                return

            parts = [p for p in path.split("/") if p]
            # /api/diagnostics/<pid>
            if len(parts) == 3 and parts[0] == "api" and parts[1] == "diagnostics":
                adapter = self.server.controller.registry.get(parts[2])
                diag = adapter.run_diagnostics()
                self._send_json(200, diag)
                return

            # /api/platforms/<pid>/action
            if len(parts) == 4 and parts[0] == "api" and parts[1] == "platforms" and parts[3] == "action":
                adapter = self.server.controller.registry.get(parts[2])
                res = adapter.platform_action(str(body.get("action") or ""), body.get("payload") or {})
                snap = self.server.controller.refresh(force_refresh=False)
                self._send_json(200, {**res, "snapshot": snap})
                return

            # /api/platforms/<pid>/scheduler
            if len(parts) == 4 and parts[0] == "api" and parts[1] == "platforms" and parts[3] == "scheduler":
                adapter = self.server.controller.registry.get(parts[2])
                res = adapter.scheduler_action(str(body.get("action") or ""), body.get("payload") or {})
                snap = self.server.controller.refresh(force_refresh=False)
                self._send_json(200, {**res, "snapshot": snap})
                return

            # /api/platforms/<pid>/service
            if len(parts) == 4 and parts[0] == "api" and parts[1] == "platforms" and parts[3] == "service":
                adapter = self.server.controller.registry.get(parts[2])
                res = adapter.service_action(str(body.get("action") or ""))
                snap = self.server.controller.refresh(force_refresh=False)
                self._send_json(200, {**res, "snapshot": snap})
                return

            # /api/platforms/<pid>/accounts/<aid>/action
            if (
                len(parts) == 6
                and parts[0] == "api"
                and parts[1] == "platforms"
                and parts[3] == "accounts"
                and parts[5] == "action"
            ):
                adapter = self.server.controller.registry.get(parts[2])
                action_name = str(body.get("action") or "")
                res = adapter.account_action(parts[4], action_name, body.get("payload") or {})
                snap = self.server.controller.refresh(force_refresh=action_name == "refresh")
                self._send_json(200, {**res, "snapshot": snap})
                return

            self._send_json(404, {"error": "not_found"})
        except AdapterError as exc:
            self._send_json(400, {"ok": False, "error": "adapter_error", "message": str(exc)})
        except Exception as exc:
            self._send_json(500, {"ok": False, "error": "internal_error", "message": sanitize_text(str(exc))})

    def do_PATCH(self) -> None:  # noqa: N802
        if not self._valid_host():
            self._send_json(403, {"error": "invalid_host"})
            return
        if not self._valid_token():
            self._send_json(403, {"error": "invalid_token", "message": "本地会话令牌校验失败。"})
            return
        path = urlparse(self.path).path
        if path != "/api/settings":
            self._send_json(404, {"error": "not_found"})
            return
        try:
            body = self._read_json()
            res = self.server.controller.update_settings(body)
            self._send_json(200, res)
        except ValueError as exc:
            self._send_json(400, {"ok": False, "error": "validation", "message": str(exc)})
        except Exception as exc:
            self._send_json(500, {"ok": False, "error": "internal_error", "message": sanitize_text(str(exc))})
