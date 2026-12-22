"""Integration tests for loopback HTTP API security & Stop-All isolation."""

from __future__ import annotations

import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from hub.adapters.base import AdapterRegistry, PlatformAdapter
from hub.models import ServiceState
from hub.server import HubController, HubHTTPServer
from hub.store import HubStore


class _FakeAdapter(PlatformAdapter):
    def __init__(self, pid: str, name: str, *, running: bool = True, has_external: bool = False) -> None:
        self.platform_id = pid
        self.display_name = name
        self.status = "active"
        self.running = running
        self.has_external = has_external
        self.stop_calls = 0
        self.external_stopped = False

    def capabilities(self) -> dict[str, bool]:
        return {"service_control": True}

    def get_snapshot(self, *, force_refresh: bool = False, mask_emails: bool = True) -> dict:
        services = [
            ServiceState(
                id=f"{self.platform_id}-svc",
                name=f"{self.display_name} Service",
                platform=self.platform_id,
                managed_by_hub=True,
                installed=True,
                running=self.running,
            ).to_dict()
        ]
        if self.has_external:
            services.append(
                ServiceState(
                    id="external-service",
                    name="AURELIS Personal",
                    platform=self.platform_id,
                    managed_by_hub=False,
                    installed=True,
                    running=True,
                    can_control=False,
                ).to_dict()
            )
        return {
            "platform": self.descriptor(),
            "accounts": [],
            "services": services,
            "scheduler": {"platform": self.platform_id, "service": services[0], "strategies": [], "notes": []},
            "alerts": [],
            "summary": {
                "total": 0,
                "available": 0,
                "in_scheduler": 0,
                "current_account": None,
                "active_sessions": 0,
                "last_used_at": None,
                "service_running": self.running,
            },
            "error": None,
        }

    def service_action(self, action: str) -> dict:
        if action == "stop":
            self.stop_calls += 1
            self.running = False
            return {"ok": True, "running": False, "message": "已停止"}
        if action == "start":
            self.running = True
            return {"ok": True, "running": True, "message": "已启动"}
        return {"ok": True}


class TestHubServer(unittest.TestCase):
    def setUp(self) -> None:
        # Offline: never query the live Mihomo panel (127.0.0.1:8765) for egress state.
        offline = patch("hub.server.collect_network_state", return_value={"platforms": {}})
        offline.start()
        self.addCleanup(offline.stop)
        self._tmp = tempfile.TemporaryDirectory()
        self.store = HubStore(Path(self._tmp.name))
        self.claude = _FakeAdapter("claude", "Claude", running=True)
        self.gpt = _FakeAdapter("gpt", "GPT / Codex", running=True, has_external=True)
        reg = AdapterRegistry()
        reg.register(self.claude)
        reg.register(self.gpt)
        self.controller = HubController(self.store, reg)
        self.token = "test-secret-token"
        self.server = HubHTTPServer(("127.0.0.1", 0), self.controller, token=self.token)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._tmp.cleanup()

    def _req(self, method: str, path: str, body: dict | None = None, *, token: str | None = None, host: str | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {"Host": host or f"127.0.0.1:{self.port}"}
        if token is not None:
            headers["X-Hub-Token"] = token
        raw = None
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=raw, headers=headers)
        resp = conn.getresponse()
        data = json.loads(resp.read().decode("utf-8"))
        conn.close()
        return resp.status, data

    def test_refuses_non_loopback_bind(self) -> None:
        with self.assertRaises(ValueError):
            HubHTTPServer(("0.0.0.0", 0), self.controller)

    def test_host_and_token_guards(self) -> None:
        st, _ = self._req("GET", "/api/health", host="evil.example.com")
        self.assertEqual(st, 403)

        st2, _ = self._req("POST", "/api/refresh", {}, token="wrong")
        self.assertEqual(st2, 403)

        st3, body = self._req("GET", "/api/snapshot")
        self.assertEqual(st3, 200)
        self.assertEqual(body["overview"]["running_managed_services"], 2)
        self.assertEqual(body["overview"]["running_services"], 3)  # includes external AURELIS Personal

    def test_platform_isolation_and_stop_all(self) -> None:
        # Stopping Claude must NOT affect GPT
        st, _ = self._req("POST", "/api/platforms/claude/service", {"action": "stop"}, token=self.token)
        self.assertEqual(st, 200)
        self.assertFalse(self.claude.running)
        self.assertTrue(self.gpt.running)

        # Restart Claude, then Stop All managed
        self._req("POST", "/api/platforms/claude/service", {"action": "start"}, token=self.token)
        self.assertTrue(self.claude.running)

        st_all, res = self._req("POST", "/api/services/stop-all", {}, token=self.token)
        self.assertEqual(st_all, 200)
        self.assertTrue(res["ok"])
        self.assertFalse(self.claude.running)
        self.assertFalse(self.gpt.running)
        # External unmanaged service remains untouched
        ext_svcs = [s for s in res["snapshot"]["services"] if not s["managed_by_hub"]]
        self.assertEqual(len(ext_svcs), 1)
        self.assertTrue(ext_svcs[0]["running"])

    def test_session_token_persists_across_server_restarts(self) -> None:
        s1 = HubHTTPServer(("127.0.0.1", 0), self.controller)
        tok1 = s1.token
        s1.server_close()

        token_file = self.store.data_dir / "session_token"
        self.assertTrue(token_file.is_file())
        self.assertEqual(token_file.stat().st_mode & 0o777, 0o600)

        s2 = HubHTTPServer(("127.0.0.1", 0), self.controller)
        t2 = threading.Thread(target=s2.serve_forever, daemon=True)
        t2.start()
        try:
            self.assertEqual(s2.token, tok1)
            port2 = s2.server_address[1]
            conn = http.client.HTTPConnection("127.0.0.1", port2, timeout=5)
            conn.request(
                "POST",
                "/api/refresh",
                body=b"{}",
                headers={"Host": f"127.0.0.1:{port2}", "X-Hub-Token": tok1, "Content-Type": "application/json"},
            )
            resp = conn.getresponse()
            resp.read()
            conn.close()
            self.assertEqual(resp.status, 200)
        finally:
            s2.shutdown()
            s2.server_close()


if __name__ == "__main__":
    unittest.main()
