"""Unit tests for modular platform adapters (strictly offline & zero-quota)."""

from __future__ import annotations

from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from hub.adapters import AdapterError, AdapterRegistry, AntigravityAdapter, ClaudeAdapter, GptAdapter
from hub.adapters.antigravity import parse_agy_usage_json
from hub.models import ServiceState
from hub.store import HubStore


class TestAdapters(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = HubStore(Path(self._tmp.name))
        # Never talk to the live Antigravity scheduler on :4319: get_snapshot() would push the fake
        # seats below into it and set_strategy would persist into the real registry.
        # Likewise never query the live Mihomo panel (127.0.0.1:8765) for the Claude guard's egress state.
        for target, value in (
            ("hub.adapters.antigravity._sched_http", None),
            ("hub.claude_guard.collect_network_state", {"platforms": {}}),
            ("hub.adapters.antigravity.agy_dispatcher_replaced", False),
        ):
            offline = patch(target, return_value=value)
            offline.start()
            self.addCleanup(offline.stop)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_registry_and_antigravity_multi_account(self) -> None:
        reg = AdapterRegistry()
        ag = AntigravityAdapter(self.store)
        reg.register(ag)
        self.assertEqual(len(reg.descriptors()), 1)

        # Seed isolated team seats in test registry (no personal emails shipped in default seed)
        ag._save_registry(
            {
                "current_id": "personal",
                "strategy": "concurrent_balance",
                "profiles": [
                    {"id": "personal", "slot": 1, "name": "个人主账号", "alias": "personal", "email": "user@example.com", "plan": "Google Personal", "mode": "default", "home_dir": None, "builtin": True, "enabled": True, "in_scheduler": True},
                    {"id": "agy-main", "slot": 2, "name": "agy-main", "alias": "agy-main", "email": "team@example.org", "plan": "Gemini Team Standard", "mode": "isolated", "home_dir": str(Path(self._tmp.name) / "agy-main"), "builtin": False, "enabled": True, "in_scheduler": True},
                    {"id": "agy01", "slot": 3, "name": "agy01", "alias": "agy01", "email": "seat01@example.org", "plan": "Gemini Team Standard", "mode": "isolated", "home_dir": str(Path(self._tmp.name) / "agy01"), "builtin": False, "enabled": True, "in_scheduler": True},
                    {"id": "agy02", "slot": 4, "name": "agy02", "alias": "agy02", "email": "seat02@example.org", "plan": "Gemini Team Standard", "mode": "isolated", "home_dir": str(Path(self._tmp.name) / "agy02"), "builtin": False, "enabled": True, "in_scheduler": True},
                    {"id": "agy03", "slot": 5, "name": "agy03", "alias": "agy03", "email": "seat03@example.org", "plan": "Gemini Team Standard", "mode": "isolated", "home_dir": str(Path(self._tmp.name) / "agy03"), "builtin": False, "enabled": True, "in_scheduler": True},
                    {"id": "agy04", "slot": 6, "name": "agy04", "alias": "agy04", "email": "seat04@example.org", "plan": "Gemini Team Standard", "mode": "isolated", "home_dir": str(Path(self._tmp.name) / "agy04"), "builtin": False, "enabled": True, "in_scheduler": True},
                ],
            }
        )

        sample_personal_json = (
            '{"status":"SUCCESS","command":{"name":"usage","data":{"groups":['
            '{"name":"Gemini Models","description":"Models within this group: Gemini 4 Neon, Gemini 4 Hydrogen","buckets":['
            '{"id":"gemini-weekly","window":"weekly","remaining_fraction":0.62,"reset_time":"2099-01-05T00:00:00Z"},'
            '{"id":"gemini-5h","window":"5h","remaining_fraction":0.14,"reset_time":"2099-01-01T05:00:00Z"}]},'
            '{"name":"Claude and GPT models","buckets":['
            '{"id":"3p-weekly","window":"weekly","remaining_fraction":1.0}]}]}}}'
        )
        sample_team_json = (
            '{"status":"SUCCESS","command":{"name":"usage","data":{"groups":['
            '{"name":"Gemini Models","description":"Models within this group: Gemini 4 Hydrogen","buckets":['
            '{"id":"gemini-weekly","window":"weekly","remaining_fraction":0.9577,"reset_time":"2099-01-06T00:00:00Z"}]}]}}}'
        )
        p_personal = parse_agy_usage_json(sample_personal_json)
        self.assertTrue(p_personal["ok"])
        self.assertEqual(p_personal["five_hour"].remaining_percent, 14.0)
        self.assertEqual(p_personal["weekly"].remaining_percent, 62.0)
        self.assertEqual(len(p_personal["scoped"]), 1)

        p_team = parse_agy_usage_json(sample_team_json)
        self.assertTrue(p_team["ok"])
        self.assertIsNone(p_team["five_hour"])
        self.assertEqual(p_team["weekly"].remaining_percent, 95.8)

        def fake_probe(prof, *, force=False):
            if prof["id"] == "personal":
                return {
                    "checked_at": "2026-12-16T21:00:00+00:00",
                    "signed_in": True,
                    "signed_in_email": "user@example.com",
                    "five_hour": p_personal["five_hour"],
                    "weekly": p_personal["weekly"],
                    "scoped": p_personal["scoped"],
                    "models_desc": p_personal["models_desc"],
                    "error": None,
                }
            if prof["id"] == "agy-main":
                return {
                    "checked_at": "2026-12-16T21:00:00+00:00",
                    "signed_in": True,
                    "signed_in_email": "team@example.org",
                    "five_hour": None,
                    "weekly": p_team["weekly"],
                    "scoped": [],
                    "models_desc": p_team["models_desc"],
                    "error": None,
                }
            if prof["id"] == "agy02":  # signed in with the WRONG Google account
                return {
                    "checked_at": "2026-12-16T21:00:00+00:00",
                    "signed_in": True,
                    "signed_in_email": "user@example.com",
                    "five_hour": p_personal["five_hour"],
                    "weekly": p_personal["weekly"],
                    "scoped": [],
                    "models_desc": p_personal["models_desc"],
                    "error": None,
                }
            return {
                "checked_at": "2026-12-16T21:00:00+00:00",
                "signed_in": False,
                "signed_in_email": None,
                "five_hour": None,
                "weekly": None,
                "scoped": [],
                "models_desc": None,
                "error": None,
            }

        with patch.object(ag, "_probe_profile", side_effect=fake_probe):
            snap = ag.get_snapshot(mask_emails=True)

        self.assertEqual(snap["platform"]["status"], "active")
        self.assertEqual(snap["summary"]["total"], 6)
        self.assertEqual(snap["summary"]["available"], 2)
        self.assertEqual(snap["summary"]["recommended_account"], "agy-main")
        ids = [a["id"] for a in snap["accounts"]]
        self.assertEqual(ids, ["personal", "agy-main", "agy01", "agy02", "agy03", "agy04"])
        by_id = {a["id"]: a for a in snap["accounts"]}
        self.assertEqual(by_id["personal"]["status"], "warning")  # 14% 5h remaining
        self.assertEqual(by_id["agy-main"]["status"], "available")
        self.assertFalse(by_id["agy-main"]["five_hour"]["known"])
        self.assertEqual(by_id["agy-main"]["weekly"]["remaining_percent"], 95.8)
        self.assertEqual(by_id["agy01"]["status"], "logged_out")
        # Wrong-account sign-in must never be counted as available / recommended or leak duplicate quota
        self.assertEqual(by_id["agy02"]["status"], "unknown")
        self.assertFalse(by_id["agy02"]["five_hour"]["known"])
        self.assertFalse(by_id["agy02"]["weekly"]["known"])
        self.assertIn("user@example.com", by_id["agy02"]["error_reason"])
        self.assertEqual(ag._login_cmd(ag._find_profile(ag._load_registry(), "agy01"))[:2], ["env", "AGY_LOGIN_HINT=seat01@example.org"])

        # Test state-changing actions
        self.assertTrue(ag.account_action("agy-main", "set_current")["ok"])
        self.assertTrue(ag.account_action("agy01", "set_note", {"note": "团队测试号"})["ok"])
        self.assertTrue(ag.account_action("agy02", "disable")["ok"])
        self.assertTrue(ag.scheduler_action("set_strategy", {"strategy": "concurrent_balance"})["ok"])
        self.assertTrue(ag.scheduler_action("set_strategy", {"strategy": "sticky_priority"})["ok"])
        with self.assertRaises(AdapterError):
            ag.account_action("personal", "remove")  # Builtin protected
        with self.assertRaises(AdapterError):
            ag.service_action("invalid_action")

    def test_claude_adapter_no_stale_offline_leakage(self) -> None:
        adapter = ClaudeAdapter(self.store)
        fake_list = [
            {"slot": 1, "name": "work", "email": "u@example.com", "default": False, "plan": "Claude Pro"},
            {"slot": 2, "name": "company2", "email": "u@example.com", "default": True, "plan": "Claude Pro"},
        ]
        fake_usage = [
            {"name": "work", "slot": 1, "status": "expired", "error": "login expired"},
            {
                "name": "company2",
                "slot": 2,
                "status": "ok",
                "limits": {
                    "five_hour": {"percent": 20, "resets_at": "2099-01-01T00:00:00Z", "known": True},
                    "weekly": {"percent": 10, "resets_at": "2099-01-05T00:00:00Z", "known": True},
                },
                "source": "live",
                "at": "2026-12-16T19:00:00Z",
            },
        ]
        fake_cu = {
            "online": False,
            "service": ServiceState(id="claude-unlimited", name="CU", platform="claude", managed_by_hub=True, installed=True, running=False),
            "status": {},
            "profiles": [
                {
                    "id": "p1",
                    "name": "u@example.com",
                    "kind": "oauth",
                    "plan": "pro",
                    "priority": 1,
                    "enabled": True,
                    "automatic": True,
                    "state": "auth_invalid",  # Stale offline state must NOT override live company2!
                    "usage_5h_percent": 99.0,
                    "usage_5h_resets_at": "2025-01-01T00:00:00Z",
                }
            ],
            "settings": {"distribute_sessions_default": False},
            "branch_pins": [],
        }

        with (
            patch.object(adapter, "_probe_cu", return_value=fake_cu),
            patch.object(adapter, "_ccam_json", side_effect=[fake_list, fake_usage]),
            patch.object(
                adapter,
                "_run_ccam",
                return_value=subprocess.CompletedProcess(["ccam"], 0, '{"name":"company2","reason":"most room"}', ""),
            ),
            patch.object(adapter, "_read_ccam_config", return_value={"default": "company2", "auto_strategy": "headroom", "auto_switch": True}),
            patch.object(adapter, "_ccam_running_sessions", return_value=0),
            patch.object(adapter, "_read_statusline", return_value=None),
        ):
            snap = adapter.get_snapshot(mask_emails=True)

        by_id = {a["id"]: a for a in snap["accounts"]}
        self.assertEqual(by_id["company2"]["status"], "available")
        self.assertEqual(by_id["company2"]["five_hour"]["remaining_percent"], 80.0)
        self.assertEqual(by_id["company2"]["weekly"]["remaining_percent"], 90.0)
        self.assertTrue(by_id["company2"]["in_scheduler"])
        # Duplicate email expired slot must NOT steal stale quota or CU link
        self.assertEqual(by_id["work"]["status"], "expired")
        self.assertFalse(by_id["work"]["five_hour"]["known"])
        self.assertIsNone(by_id["work"]["in_scheduler"])
        self.assertEqual(snap["summary"]["available"], 1)
        self.assertEqual(snap["summary"]["in_scheduler"], 1)

    def test_claude_adapter_default_wins_live_cu_on_transient_error(self) -> None:
        adapter = ClaudeAdapter(self.store)
        fake_list = [
            {"slot": 2, "name": "work", "email": "u@example.com", "default": False, "plan": "Claude Pro"},
            {"slot": 5, "name": "work4", "email": "exp@example.com", "default": False, "plan": "Claude Pro"},
            {"slot": 12, "name": "company2", "email": "u@example.com", "default": True, "plan": "Claude Pro"},
        ]
        fake_usage = [
            {"name": "work", "slot": 2, "status": "expired", "error": "login expired"},
            {"name": "work4", "slot": 5, "status": "expired", "error": "login expired"},
            {"name": "company2", "slot": 12, "status": "error", "error": "transient timeout"},
        ]
        fake_cu = {
            "online": True,
            "service": ServiceState(id="claude-unlimited", name="CU", platform="claude", managed_by_hub=True, installed=True, running=True),
            "status": {"current_profile_id": "p_exp"},
            "profiles": [
                {"id": "p_exp", "name": "exp@example.com", "kind": "oauth", "plan": "pro", "priority": 1, "enabled": True, "automatic": True, "state": "auth_invalid"},
                {"id": "p_ok", "name": "u@example.com", "kind": "oauth", "plan": "pro", "priority": 2, "enabled": True, "automatic": True, "state": "eligible", "usage_5h_percent": 18.0, "usage_7d_percent": 3.0},
            ],
            "settings": {"distribute_sessions_default": True},
            "branch_pins": [],
        }
        with (
            patch.object(adapter, "_probe_cu", return_value=fake_cu),
            patch.object(adapter, "_ccam_json", side_effect=[fake_list, fake_usage]),
            patch.object(adapter, "_run_ccam", return_value=subprocess.CompletedProcess(["ccam"], 0, '{"name":"company2"}', "")),
            patch.object(adapter, "_read_ccam_config", return_value={"default": "company2", "auto_strategy": "headroom", "auto_switch": True}),
            patch.object(adapter, "_ccam_running_sessions", return_value=0),
            patch.object(adapter, "_read_statusline", return_value=None),
        ):
            snap = adapter.get_snapshot(mask_emails=True)

        by_id = {a["id"]: a for a in snap["accounts"]}
        self.assertEqual(snap["summary"]["available"], 1)
        self.assertEqual(snap["summary"]["current_account"], "company2")
        self.assertEqual(by_id["company2"]["status"], "available")
        self.assertEqual(by_id["work"]["status"], "expired")

    def test_claude_adapter_access_token_expired_uses_live_cu_when_healthy(self) -> None:
        adapter = ClaudeAdapter(self.store)
        fake_list = [
            {"slot": 2, "name": "work", "email": "u@example.com", "default": False, "plan": "Claude Pro"},
            {"slot": 12, "name": "company2", "email": "u@example.com", "default": True, "plan": "Claude Pro"},
        ]
        fake_usage = [
            {"name": "work", "slot": 2, "status": "expired", "error": "login expired → `ccam login work`"},
            {
                "name": "company2",
                "slot": 12,
                "status": "expired",
                "source": "cache",
                "limits": {
                    "five_hour": {"percent": 0, "resets_at": "0001-01-01T00:00:00Z", "known": True},
                    "weekly": {"percent": 0, "resets_at": "0001-01-01T00:00:00Z", "known": True},
                },
                "error": "access token expired; `ccam company2` renews it when it starts",
            },
        ]
        fake_cu = {
            "online": True,
            "service": ServiceState(id="claude-unlimited", name="CU", platform="claude", managed_by_hub=True, installed=True, running=True),
            "status": {"current_profile_id": "p_ok"},
            "profiles": [
                {
                    "id": "p_ok",
                    "name": "u@example.com",
                    "kind": "oauth",
                    "plan": "pro",
                    "priority": 1,
                    "enabled": True,
                    "automatic": True,
                    "state": "eligible",
                    "usage_5h_percent": 10.0,
                    "usage_5h_resets_at": "2099-01-01T05:00:00Z",
                    "usage_7d_percent": 18.0,
                    "usage_7d_resets_at": "2099-01-05T00:00:00Z",
                }
            ],
            "settings": {"distribute_sessions_default": True},
            "branch_pins": [],
        }
        with (
            patch.object(adapter, "_probe_cu", return_value=fake_cu),
            patch.object(adapter, "_ccam_json", side_effect=[fake_list, fake_usage]),
            patch.object(adapter, "_run_ccam", return_value=subprocess.CompletedProcess(["ccam"], 0, '{"name":"company2"}', "")),
            patch.object(adapter, "_read_ccam_config", return_value={"default": "company2", "auto_strategy": "headroom", "auto_switch": True}),
            patch.object(adapter, "_ccam_running_sessions", return_value=0),
            patch.object(adapter, "_read_statusline", return_value=None),
        ):
            snap = adapter.get_snapshot(mask_emails=True)

        by_id = {a["id"]: a for a in snap["accounts"]}
        self.assertEqual(by_id["company2"]["status"], "available")
        self.assertEqual(by_id["company2"]["status_label"], "可用")
        self.assertEqual(by_id["company2"]["five_hour"]["remaining_percent"], 90.0)
        self.assertEqual(by_id["company2"]["weekly"]["remaining_percent"], 82.0)
        self.assertIsNone(by_id["company2"]["error_reason"])
        self.assertEqual(by_id["work"]["status"], "expired")
        self.assertEqual(snap["summary"]["available"], 1)
        self.assertFalse(any(al["account_id"] == "company2" for al in snap["alerts"]))

    def test_claude_adapter_auto_bypasses_cache_periodically_and_after_reset(self) -> None:
        from datetime import datetime, timezone
        import time as _time

        base_now = round(_time.time())
        reset_ts = float(base_now + 50)
        reset_iso = datetime.fromtimestamp(reset_ts, tz=timezone.utc).isoformat()

        adapter = ClaudeAdapter(self.store)
        adapter._last_live_usage_ts = float(base_now)

        fake_list = [{"slot": 1, "name": "company2", "email": "u@example.com", "default": True, "plan": "Claude Pro"}]
        fake_usage = [
            {
                "name": "company2",
                "slot": 1,
                "status": "ok",
                "source": "cache",
                "limits": {
                    "five_hour": {"percent": 100.0, "resets_at": reset_iso, "known": True},
                    "weekly": {"percent": 54.0, "resets_at": "2099-01-02T00:00:00Z", "known": True},
                },
            }
        ]
        seen_args: list[list[str]] = []

        def fake_ccam_json(args: list[str], timeout: int = 25):
            seen_args.append(list(args))
            return fake_list if args[0] == "list" else fake_usage

        fake_cu = {
            "online": False,
            "service": ServiceState(id="claude-unlimited", name="CU", platform="claude", managed_by_hub=True, installed=True, running=False),
            "status": {},
            "profiles": [],
            "settings": {},
            "branch_pins": [],
        }
        with (
            patch.object(adapter, "_probe_cu", return_value=fake_cu),
            patch.object(adapter, "_ccam_json", side_effect=fake_ccam_json),
            patch.object(adapter, "_run_ccam", return_value=subprocess.CompletedProcess(["ccam"], 0, '{"name":"company2"}', "")),
            patch.object(adapter, "_read_ccam_config", return_value={"default": "company2", "auto_strategy": "headroom", "auto_switch": True}),
            patch.object(adapter, "_ccam_running_sessions", return_value=0),
            patch.object(adapter, "_read_statusline", return_value=None),
        ):
            with patch("hub.adapters.claude.time.time", return_value=float(base_now + 10)):
                adapter.get_snapshot(force_refresh=False)
                self.assertIn(["usage", "--json"], seen_args)
                self.assertEqual(adapter._next_reset_ts, reset_ts)

            seen_args.clear()
            with patch("hub.adapters.claude.time.time", return_value=float(base_now + 60)):
                adapter.get_snapshot(force_refresh=False)
                self.assertIn(["usage", "--json", "--no-cache"], seen_args)

            seen_args.clear()
            with patch("hub.adapters.claude.time.time", return_value=float(base_now + 200)):
                adapter.get_snapshot(force_refresh=False)
                self.assertIn(["usage", "--json", "--no-cache"], seen_args)

    def test_gpt_adapter_snapshot_and_strategy(self) -> None:
        adapter = GptAdapter(self.store)
        fake_bridge = {
            "running": True,
            "pid": 12345,
            "port": 24553,
            "fixed_us": True,
            "egress_name": "美国固定 IP",
            "egress_proxy": "http://127.0.0.1:17989",
            "egress_valid": True,
            "active_bindings": 1,
            "settings": {"routingStrategy": "round_robin", "autoRedeemResetCreditsBeforeExpiry": False},
            "accounts": [
                {
                    "number": 1,
                    "alias": "42",
                    "label": "***42",
                    "account_id": "a1",
                    "enabled": True,
                    "source": "oauth",
                    "plan_type": "pro",
                    "lb_status": "quota_exceeded",
                    "lb_alias": "",
                    "deactivation_reason": None,
                    "routing_policy": "normal",
                    "computed_status": "额度耗尽",
                    "windows": {"10080": {"remaining_percent": 0.0, "resets_at": "2099-01-01T00:00:00Z"}},
                    "credits": 3455.93,
                    "active_terminals": 0,
                    "updated_at": "2026-12-16T19:00:00Z",
                    "last_used_at": "2026-12-16T18:00:00Z",
                },
                {
                    "number": 2,
                    "alias": "43",
                    "label": "***43",
                    "account_id": "a2",
                    "enabled": True,
                    "source": "linked",
                    "plan_type": "pro",
                    "lb_status": "active",
                    "lb_alias": "",
                    "deactivation_reason": None,
                    "routing_policy": "normal",
                    "computed_status": "可用",
                    "windows": {"10080": {"remaining_percent": 53.0, "resets_at": "2099-01-02T00:00:00Z"}},
                    "credits": 0.0,
                    "active_terminals": 1,
                    "updated_at": "2026-12-16T19:00:00Z",
                    "last_used_at": "2026-12-16T18:30:00Z",
                },
            ],
        }
        fake_aurelis = ServiceState(
            id="aurelis-personal",
            name="AURELIS Personal",
            platform="gpt",
            managed_by_hub=False,
            installed=True,
            running=True,
            pid=9999,
            can_control=False,
        )
        with (
            patch.object(adapter, "_call_bridge", return_value=fake_bridge),
            patch.object(adapter, "_read_offline_usage", return_value={}),
            patch.object(adapter, "_aurelis_personal_status", return_value=fake_aurelis),
        ):
            snap = adapter.get_snapshot()

        self.assertEqual(snap["summary"]["total"], 2)
        self.assertEqual(snap["summary"]["available"], 1)
        self.assertEqual(snap["accounts"][0]["credits_balance"], 3455.93)
        self.assertFalse(snap["accounts"][0]["five_hour"]["known"])  # Honest unknown when 300m absent
        self.assertEqual(snap["accounts"][1]["weekly"]["remaining_percent"], 53.0)

        # Strategy switch persists locally without mutating Codex-LB POLICY
        res = adapter.scheduler_action("set_strategy", {"strategy": "gud"})
        self.assertTrue(res["ok"])
        self.assertEqual(self.store.get_settings()["gpt_dispatch_mode"], "gud")


    def test_scheduler_start_prefers_installed_unit(self) -> None:
        from hub.adapters import antigravity as agmod

        ag = agmod.AntigravityAdapter(self.store)
        with tempfile.TemporaryDirectory() as tmp:
            unit = Path(tmp) / "ai-account-hub-agy-scheduler.service"
            for installed, expected in ((True, ["systemctl", "--user", "start"]), (False, ["systemd-run", "--user"])):
                if installed:
                    unit.write_text("[Service]\n", encoding="utf-8")
                elif unit.exists():
                    unit.unlink()
                probes = iter([None, {"status": "ok"}])
                with (
                    patch.object(agmod, "AGY_SCHED_UNIT_FILE", unit),
                    patch.object(agmod.shutil, "which", return_value="/usr/bin/x"),
                    patch.object(agmod.subprocess, "run") as run,
                    patch.object(ag, "_probe_scheduler", side_effect=lambda: next(probes)),
                    patch.object(ag, "get_snapshot", return_value={"accounts": []}),
                ):
                    ag._start_scheduler_daemon()
                launched = [c.args[0] for c in run.call_args_list if c.args[0][0] != "systemctl" or "start" in c.args[0]]
                self.assertEqual(launched[0][: len(expected)], expected, installed)

if __name__ == "__main__":
    unittest.main()
