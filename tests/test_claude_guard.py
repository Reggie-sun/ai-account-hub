"""Unit tests for Claude anti-ban preflight guard and CU concurrent launcher."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from hub.adapters.claude import ClaudeAdapter
from hub.claude_guard import (
    build_claude_env,
    build_guarded_launch_argv,
    collect_guard_status,
    parse_checkdetail_lines,
    record_and_check_ip_history,
)
from hub.store import HubStore


class TestClaudeGuard(unittest.TestCase):
    def test_parse_checkdetail_lines(self) -> None:
        raw = "\n".join(
            [
                "代理内核=ok:mihomo 运行中",
                "出口IP=ok:203.0.113.10/US",
                "地区=fail:zh_CN.UTF-8(期望en_US)",
                "ASN属性=warn:疑似机房",
            ]
        )
        items = parse_checkdetail_lines(raw)
        self.assertEqual(len(items), 4)
        self.assertEqual(items[0], {"key": "代理内核", "status": "ok", "detail": "mihomo 运行中"})
        self.assertEqual(items[2]["status"], "fail")
        self.assertEqual(items[3]["status"], "warn")

    def test_ip_history_48h_stability_and_pruning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            t0 = 1_700_000_000.0
            first = record_and_check_ip_history("203.0.113.10", data_dir=data_dir, now_ts=t0)
            self.assertTrue(first["stable"])
            self.assertEqual(first["count_48h"], 1)

            drift = record_and_check_ip_history("198.51.100.25", data_dir=data_dir, now_ts=t0 + 3600)
            self.assertFalse(drift["stable"])
            self.assertEqual(drift["count_48h"], 2)

            # After >48h, old entry is pruned
            later = record_and_check_ip_history("198.51.100.25", data_dir=data_dir, now_ts=t0 + 49 * 3600)
            self.assertTrue(later["stable"])
            self.assertEqual(later["count_48h"], 1)

    def test_build_claude_env_isolation_and_telemetry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_dir = Path(tmp) / "profiles" / "demo"
            cfg_dir.mkdir(parents=True)
            base = {
                "PATH": "/usr/bin",
                "ANTHROPIC_API_KEY": "sk-test",
                "ANTHROPIC_BASE_URL": "https://example.invalid",
                "CLAUDE_CODE_OAUTH_TOKEN": "tok",
                "CLAUDE_BROWSER_ONLY_FLAG": "1",
                "CCAM_RELAY": "1",
                "LANG": "zh_CN.UTF-8",
            }
            fake_shim = Path(tmp) / "libclaude_no_ipv6.so"
            fake_shim.write_bytes(b"shim")
            with patch("hub.claude_guard.ensure_no_ipv6_lib", return_value=fake_shim):
                env_ccam = build_claude_env(mode="ccam", base_env=base, account="demo")
            self.assertNotIn("ANTHROPIC_API_KEY", env_ccam)
            self.assertNotIn("ANTHROPIC_BASE_URL", env_ccam)
            self.assertNotIn("CLAUDE_CODE_OAUTH_TOKEN", env_ccam)
            self.assertNotIn("CLAUDE_BROWSER_ONLY_FLAG", env_ccam)
            self.assertNotIn("CCAM_RELAY", env_ccam)
            self.assertEqual(env_ccam["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"], "1")
            self.assertEqual(env_ccam["DISABLE_AUTOUPDATER"], "1")
            self.assertEqual(env_ccam["LANG"], "en_US.UTF-8")
            self.assertIn("--dns-result-order=ipv4first", env_ccam["NODE_OPTIONS"])
            self.assertEqual(env_ccam["LD_PRELOAD"], str(fake_shim))

            with (
                patch("hub.claude_guard._resolve_ccam_config_dir", return_value=cfg_dir),
                patch("hub.claude_guard.ensure_no_ipv6_lib", return_value=fake_shim),
            ):
                env_cu = build_claude_env(mode="cu-distribute", base_env=base, account="demo")
            self.assertEqual(env_cu["CLAUDE_CONFIG_DIR"], str(cfg_dir))
            self.assertEqual(env_cu["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"], "1")
            self.assertEqual(env_cu["LD_PRELOAD"], str(fake_shim))

    def test_collect_guard_status_classifies_critical_vs_advisory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = HubStore(data_dir=Path(tmp))
            last_file = Path(tmp) / "last-check.txt"
            last_file.write_text(
                "\n".join(
                    [
                        "代理内核=ok:mihomo 运行中",
                        "TUN网卡=ok",
                        "出口IP=ok:203.0.113.10/US",
                        "IP一致=ok",
                        "DNS=ok:走隧道",
                        "WebRTC=ok:仅暴露代理IP",
                        "地区=fail:zh_CN.UTF-8(期望en_US)",
                        "IPv6=fail:未关闭",
                    ]
                ),
                encoding="utf-8",
            )
            fake_shim = Path(tmp) / "libclaude_no_ipv6.so"
            fake_shim.write_bytes(b"shim")
            with (
                patch("hub.claude_guard.SWITCHER_LAST_CHECK", last_file),
                patch("hub.claude_guard.SWITCHER_SCRIPT", Path(tmp) / "missing.sh"),
                patch("hub.claude_guard.ensure_no_ipv6_lib", return_value=fake_shim),
            ):
                ok_res = collect_guard_status(live=False, store=store, claude_egress={"ip": "203.0.113.10"})
                self.assertEqual(ok_res["status"], "ok")
                self.assertEqual(ok_res["critical_failures"], [])
                by_key = {it["key"]: it for it in ok_res["items"]}
                self.assertEqual(by_key["地区"]["status"], "ok")
                self.assertEqual(by_key["IPv6"]["status"], "ok")

            with (
                patch("hub.claude_guard.SWITCHER_LAST_CHECK", last_file),
                patch("hub.claude_guard.SWITCHER_SCRIPT", Path(tmp) / "missing.sh"),
                patch("hub.claude_guard.ensure_no_ipv6_lib", return_value=None),
            ):
                warn_res = collect_guard_status(live=False, store=store, claude_egress={"ip": "203.0.113.10"})
                self.assertEqual(warn_res["status"], "warn")
                self.assertEqual(warn_res["critical_failures"], [])

                last_file.write_text("代理内核=fail:未运行\nDNS=fail:泄漏\n", encoding="utf-8")
                fail_res = collect_guard_status(live=False, store=store, claude_egress={"ip": "203.0.113.10"})
                self.assertEqual(fail_res["status"], "fail")
                self.assertEqual(len(fail_res["critical_failures"]), 2)

    def test_guarded_launch_argv_and_adapter_cu_pool(self) -> None:
        argv = build_guarded_launch_argv(mode="cu-distribute")
        self.assertIn("hub.claude_guard", argv)
        self.assertIn("cu-distribute", argv)

        with tempfile.TemporaryDirectory() as tmp:
            adapter = ClaudeAdapter(HubStore(data_dir=Path(tmp)))
            with patch.object(adapter, "_probe_cu", return_value={"online": True}):
                with patch(
                    "hub.adapters.claude.launch_in_terminal",
                    return_value={"launched": True, "terminal": "gnome-terminal"},
                ) as mock_launch:
                    out = adapter.platform_action("launch_cu_pool")
            self.assertTrue(out["ok"])
            launched_cmd = mock_launch.call_args.args[0]
            self.assertIn("hub.claude_guard", launched_cmd)
            self.assertIn("cu-distribute", launched_cmd)


if __name__ == "__main__":
    unittest.main()
