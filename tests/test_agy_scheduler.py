"""Unit tests for the independent Antigravity concurrent scheduler (`agu` / `agud`)."""

from __future__ import annotations

import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest

from hub.adapters.antigravity import AntigravityAdapter
from hub.agy_scheduler import AgySchedulerEngine, AgySchedulerServer
from hub.store import HubStore


class TestAgyScheduler(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = HubStore(Path(self._tmp.name))
        self.adapter = AntigravityAdapter(self.store)
        self.adapter._save_registry(
            {
                "current_id": "personal",
                "strategy": "concurrent_balance",
                "profiles": [
                    {"id": "personal", "slot": 1, "name": "个人主账号", "email": "user@example.com", "plan": "Google Personal", "mode": "default", "home_dir": None, "builtin": True, "enabled": True, "in_scheduler": True},
                    {"id": "agy-main", "slot": 2, "name": "agy-main", "email": "team@example.org", "plan": "Gemini Team Standard", "mode": "isolated", "home_dir": str(Path(self._tmp.name) / "agy-main"), "builtin": False, "enabled": True, "in_scheduler": True},
                    {"id": "agy01", "slot": 3, "name": "agy01", "email": "seat01@example.org", "plan": "Gemini Team Standard", "mode": "isolated", "home_dir": str(Path(self._tmp.name) / "agy01"), "builtin": False, "enabled": True, "in_scheduler": True},
                    {"id": "agy02", "slot": 4, "name": "agy02", "email": "seat02@example.org", "plan": "Gemini Team Standard", "mode": "isolated", "home_dir": str(Path(self._tmp.name) / "agy02"), "builtin": False, "enabled": True, "in_scheduler": True},
                    {"id": "agy03", "slot": 5, "name": "agy03", "email": "seat03@example.org", "plan": "Gemini Team Standard", "mode": "isolated", "home_dir": str(Path(self._tmp.name) / "agy03"), "builtin": False, "enabled": True, "in_scheduler": True},
                    {"id": "agy04", "slot": 6, "name": "agy04", "email": "seat04@example.org", "plan": "Gemini Team Standard", "mode": "isolated", "home_dir": str(Path(self._tmp.name) / "agy04"), "builtin": False, "enabled": True, "in_scheduler": True},
                ],
            }
        )
        self.engine = AgySchedulerEngine(self.store)
        self.engine.sync_accounts(
            [
                {
                    "id": "personal",
                    "name": "个人主账号",
                    "email": "user@example.com",
                    "plan": "Google Personal",
                    "status": "available",
                    "weekly": {"remaining_percent": 58.0, "known": True},
                    "five_hour": {"remaining_percent": 95.0, "known": True},
                    "scoped_windows": [{"label": "Claude / GPT 周", "remaining_percent": 100.0}],
                    "meta": {"mode": "default", "models_desc": "Gemini 4 Neon, Gemini 4 Carbon, Gemini 4 Hydrogen"},
                },
                {
                    "id": "agy-main",
                    "name": "agy-main",
                    "email": "team@example.org",
                    "plan": "Gemini Team Standard",
                    "status": "available",
                    "weekly": {"remaining_percent": 96.0, "known": True},
                    "five_hour": {"remaining_percent": None, "known": False},
                    "scoped_windows": [],
                    "meta": {"mode": "isolated", "models_desc": "Models within this group: Gemini 4 Hydrogen"},
                },
                {
                    "id": "agy01",
                    "name": "agy01",
                    "email": "seat01@example.org",
                    "plan": "Gemini Team Standard",
                    "status": "available",
                    "weekly": {"remaining_percent": 100.0, "known": True},
                    "five_hour": {"remaining_percent": None, "known": False},
                    "scoped_windows": [],
                    "meta": {"mode": "isolated", "models_desc": "Models within this group: Gemini 4 Hydrogen"},
                },
                {
                    "id": "agy02",
                    "name": "agy02",
                    "email": "seat02@example.org",
                    "plan": "Gemini Team Standard",
                    "status": "available",
                    "weekly": {"remaining_percent": 100.0, "known": True},
                    "five_hour": {"remaining_percent": None, "known": False},
                    "scoped_windows": [],
                    "meta": {"mode": "isolated", "models_desc": "Models within this group: Gemini 4 Hydrogen"},
                },
                {
                    "id": "agy03",
                    "name": "agy03",
                    "email": "seat03@example.org",
                    "plan": "Gemini Team Standard",
                    "status": "logged_out",
                    "weekly": {"remaining_percent": None, "known": False},
                    "five_hour": {"remaining_percent": None, "known": False},
                    "scoped_windows": [],
                    "meta": {"mode": "isolated"},
                },
                {
                    "id": "agy04",
                    "name": "agy04",
                    "email": "seat04@example.org",
                    "plan": "Gemini Team Standard",
                    "status": "logged_out",
                    "weekly": {"remaining_percent": None, "known": False},
                    "five_hour": {"remaining_percent": None, "known": False},
                    "scoped_windows": [],
                    "meta": {"mode": "isolated"},
                },
            ]
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_concurrent_balance_spreads_across_all_4_healthy_seats(self) -> None:
        leased_ids = []
        lease_tokens = []
        for _ in range(4):
            res = self.engine.lease(strategy="concurrent_balance", pid=None)
            self.assertTrue(res["ok"])
            leased_ids.append(res["account"]["id"])
            lease_tokens.append(res["lease_id"])

        self.assertEqual(set(leased_ids), {"personal", "agy-main", "agy01", "agy02"})
        self.assertEqual(self.engine.status()["concurrency"], 4)

        freed = leased_ids[1]
        self.engine.release(lease_tokens[1])
        self.assertEqual(self.engine.status()["concurrency"], 3)
        nxt = self.engine.lease(strategy="concurrent_balance", pid=None)
        self.assertEqual(nxt["account"]["id"], freed)

    def test_model_aware_routing_filters_hydrogen_only_team_seats(self) -> None:
        res_neon = self.engine.lease(strategy="concurrent_balance", model="gemini-4-neon-high", pid=None)
        self.assertTrue(res_neon["ok"])
        self.assertEqual(res_neon["account"]["id"], "personal")

        res_claude = self.engine.lease(strategy="concurrent_balance", model="claude-sonnet-5-5-low", pid=None)
        self.assertTrue(res_claude["ok"])
        self.assertEqual(res_claude["account"]["id"], "personal")

        res_h = self.engine.lease(strategy="concurrent_balance", model="gemini-4-hydrogen-high", pid=None)
        self.assertTrue(res_h["ok"])
        self.assertIn(res_h["account"]["id"], {"agy01", "agy02"})

    def test_loopback_http_server_and_non_loopback_rejection(self) -> None:
        with self.assertRaises(ValueError):
            AgySchedulerServer(self.engine, host="0.0.0.0", port=0)

        srv = AgySchedulerServer(self.engine, host="127.0.0.1", port=0)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
            conn.request("GET", "/api/status", headers={"Host": f"127.0.0.1:{port}"})
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            st = json.loads(resp.read())
            self.assertEqual(st["status"], "ok")
            conn.close()

            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
            conn.request(
                "POST",
                "/api/lease",
                body=json.dumps({"strategy": "weekly_headroom"}),
                headers={"Host": f"127.0.0.1:{port}", "Content-Type": "application/json"},
            )
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            leased = json.loads(resp.read())
            self.assertIn(leased["account"]["id"], {"agy01", "agy02"})
            conn.close()
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
