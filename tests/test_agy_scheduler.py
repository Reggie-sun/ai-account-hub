"""Unit tests for the independent Antigravity concurrent scheduler (`agu` / `agud`)."""

from __future__ import annotations

from contextlib import redirect_stderr
import http.client
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
import unittest.mock
from unittest.mock import patch

from hub import agy_scheduler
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

    def test_session_sticky_spreads_concurrent_leases_and_skips_low_seats(self) -> None:
        first = self.engine.lease(strategy="session_sticky", pid=None)
        second = self.engine.lease(strategy="session_sticky", pid=None)
        self.assertTrue(first["ok"] and second["ok"])
        # Fewest live leases first, then highest remaining weekly quota (agy01/agy02 at 100% > agy-main 96% > personal 58%)
        self.assertEqual(first["account"]["id"], "agy01")
        self.assertEqual(second["account"]["id"], "agy02")
        self.assertEqual(first["candidates"], 4)

        accounts = list(self.engine._accounts_cache.values())
        for acc in accounts:
            if acc["id"] == "agy-main":
                acc["weekly"] = {"remaining_percent": 5.0, "known": True}
        self.engine.sync_accounts(accounts)
        third = self.engine.lease(strategy="session_sticky", pid=None)
        self.assertEqual(third["account"]["id"], "personal")  # agy-main is under 10% and skipped
        self.assertEqual(third["candidates"], 3)

    def test_session_sticky_prefers_newer_higher_quota_personal_seat_for_neon(self) -> None:
        reg = self.adapter._load_registry()
        reg["profiles"].append(
            {
                "id": "agy07",
                "slot": 7,
                "name": "agy07",
                "email": "fresh@example.com",
                "plan": "Google Personal",
                "mode": "isolated",
                "home_dir": str(Path(self._tmp.name) / "agy07"),
                "builtin": False,
                "enabled": True,
                "in_scheduler": True,
            }
        )
        self.adapter._save_registry(reg)
        accounts = list(self.engine._accounts_cache.values())
        accounts.append(
            {
                "id": "agy07",
                "name": "agy07",
                "email": "fresh@example.com",
                "plan": "Google Personal",
                "status": "available",
                "weekly": {"remaining_percent": 100.0, "known": True},
                "five_hour": {"remaining_percent": 100.0, "known": True},
                "scoped_windows": [{"label": "Claude / GPT 周", "remaining_percent": 100.0}],
                "meta": {"mode": "isolated", "models_desc": "Gemini 4 Neon, Gemini 4 Carbon, Gemini 4 Hydrogen"},
            }
        )
        self.engine.sync_accounts(accounts)

        first = self.engine.lease(strategy="session_sticky", model="gemini-4-neon-high", pid=None)
        second = self.engine.lease(strategy="session_sticky", model="gemini-4-neon-high", pid=None)
        self.assertTrue(first["ok"] and second["ok"])
        self.assertEqual(first["account"]["id"], "agy07")
        self.assertEqual(second["account"]["id"], "personal")

    def test_pick_seat_and_desktop_app_cli_do_not_hold_lease(self) -> None:
        picked = self.engine.pick_seat(strategy="session_sticky")
        self.assertTrue(picked["ok"])
        self.assertEqual(picked["account"]["id"], "agy01")
        self.assertEqual(self.engine.status()["concurrency"], 0)

        err = io.StringIO()
        with (
            patch.object(agy_scheduler, "_http_json", side_effect=[(200, {"status": "ok"}), (200, picked)]),
            patch.object(agy_scheduler.subprocess, "call", return_value=0) as call_mock,
            redirect_stderr(err),
        ):
            rc = agy_scheduler.main(["app"])
        self.assertEqual(rc, 0)
        call_mock.assert_called_once()
        called_cmd = call_mock.call_args[0][0]
        self.assertEqual(called_cmd[0], str(agy_scheduler.DESKTOP_APP_RUNNER))
        self.assertEqual(called_cmd[1], picked["account"]["home_dir"])
        self.assertIn("agy01", err.getvalue())

    def test_adapter_open_and_launch_desktop_app(self) -> None:
        fake_ok = unittest.mock.MagicMock(returncode=0, stdout="", stderr="")
        with patch("hub.adapters.antigravity.subprocess.run", return_value=fake_ok) as run_mock:
            res_acc = self.adapter.account_action("agy01", "open_desktop_app")
        self.assertTrue(res_acc["ok"])
        self.assertIn("agy01", res_acc["message"])
        self.assertIn("agy-app.sh", run_mock.call_args[0][0][0])

        picked_payload = (
            200,
            {
                "ok": True,
                "reason": "会话粘性（周剩 100%）",
                "account": {"id": "agy02", "name": "agy02", "mode": "isolated", "home_dir": str(Path(self._tmp.name) / "agy02")},
            },
        )
        with (
            patch("hub.adapters.antigravity._sched_http", return_value=picked_payload),
            patch("hub.adapters.antigravity.subprocess.run", return_value=fake_ok) as run_mock2,
        ):
            res_plat = self.adapter.platform_action("launch_desktop_app")
        self.assertTrue(res_plat["ok"])
        self.assertIn("agy02", res_plat["message"])
        self.assertEqual(run_mock2.call_args[0][0][1], str(Path(self._tmp.name) / "agy02"))

    def test_session_sticky_single_seat_takes_every_lease(self) -> None:
        accounts = list(self.engine._accounts_cache.values())
        for acc in accounts:
            if acc["id"] != "personal":
                acc["status"] = "logged_out"
        self.engine.sync_accounts(accounts)
        leases = [self.engine.lease(strategy="session_sticky", pid=None) for _ in range(2)]
        self.assertEqual([item["account"]["id"] for item in leases], ["personal", "personal"])
        self.assertEqual([item["candidates"] for item in leases], [1, 1])

        lease = {
            "ok": True, "lease_id": "x", "reason": "r", "concurrency": 2, "candidates": 1,
            "account": {"id": "personal", "name": "个人主账号", "email": "", "mode": "default", "home_dir": None},
        }
        proc = unittest.mock.MagicMock()
        proc.wait.return_value = 0
        err = io.StringIO()
        with (
            patch.object(agy_scheduler, "_http_json", side_effect=[(200, {"status": "ok"}), (200, lease), (200, {})]),
            patch.object(agy_scheduler.subprocess, "Popen", return_value=proc),
            redirect_stderr(err),
        ):
            self.assertEqual(agy_scheduler.main(["run", "--strategy", "session_sticky", "--", "-p", "hi"]), 0)
        self.assertIn("只有 1 个可用 Antigravity 席位", err.getvalue())

    def test_session_sticky_is_default_strategy(self) -> None:
        reg = self.adapter._load_registry()
        reg.pop("strategy")
        self.adapter._save_registry(reg)
        self.assertEqual(self.engine.lease(pid=None)["strategy"], "session_sticky")

    def test_cli_refuses_when_daemon_unavailable(self) -> None:
        err = io.StringIO()
        with (
            patch.object(agy_scheduler, "_http_json", return_value=None),
            patch.object(agy_scheduler, "_start_daemon_once", return_value=False) as start,
            patch.object(agy_scheduler.subprocess, "Popen") as popen,
            redirect_stderr(err),
        ):
            rc = agy_scheduler.main(["run", "--strategy", "session_sticky"])
        self.assertEqual(rc, agy_scheduler.EX_UNAVAILABLE)
        start.assert_called_once()
        popen.assert_not_called()
        self.assertIn("不会改用默认账号", err.getvalue())

    def test_cli_no_eligible_seat_returns_75(self) -> None:
        with (
            patch.object(agy_scheduler, "_http_json", side_effect=[(200, {"status": "ok"}), (409, {"ok": False, "error": "none"})]),
            patch.object(agy_scheduler.subprocess, "Popen") as popen,
            redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(agy_scheduler.main(["run"]), agy_scheduler.EX_TEMPFAIL)
        popen.assert_not_called()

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
