"""Unit tests for read-only egress IP extraction and network status."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from hub.egress import annotate_account_egress, collect_network_state, extract_ip, merge_probe_into_network


class TestEgress(unittest.TestCase):
    def test_extract_ip(self) -> None:
        self.assertEqual(extract_ip("个人 · 203.0.113.10"), "203.0.113.10")
        self.assertEqual(extract_ip("Direct-203.0.113.20（直连）"), "203.0.113.20")
        self.assertIsNone(extract_ip("香港HK02"))
        self.assertIsNone(extract_ip(None))

    def test_collect_network_state_from_mock_panel(self) -> None:
        mock_panel = {
            "effectiveChain": ["PROXY", "美国服务器", "个人 · 203.0.113.10"],
            "fixedAuthVersions": {"个人 · 203.0.113.10": 6, "公司 · 198.51.100.25": 4},
            "proxyGroups": {
                "美国固定 IP": {
                    "now": "个人 · 203.0.113.10",
                    "all": ["个人 · 203.0.113.10", "公司 · 198.51.100.25"],
                },
                "美国服务器": {"now": "个人 · 203.0.113.10"},
                "AURELIS": {"now": "Direct-203.0.113.10（直连）"},
            },
        }
        with (
            patch("hub.egress._read_claude_company_egress", return_value={"available": True, "running": True, "ip": "198.51.100.25", "proxy": "http://127.0.0.1:18925", "port": 18925, "label": "公司直连出口"}),
            patch("hub.egress._read_aurelis_personal_ip", return_value={"ip": "203.0.113.10", "line": "demo-line", "name": "示例专线"}),
            patch("hub.egress._read_antigravity_proxy", return_value={"proxy": "http://127.0.0.1:17988", "port": 17988, "node": "Direct-203.0.113.10（直连）", "ip": "203.0.113.10"}),
        ):
            net = collect_network_state(panel_data=mock_panel)

        self.assertTrue(net["panel_online"])
        self.assertEqual(net["platforms"]["claude"]["ip"], "203.0.113.10")
        self.assertEqual(net["platforms"]["claude"]["secondary"]["ip"], "198.51.100.25")
        self.assertEqual(net["platforms"]["gpt"]["ip"], "203.0.113.10")
        self.assertEqual(net["platforms"]["gpt"]["auth_ip_version"], "IPv6")
        self.assertEqual(net["platforms"]["gpt"]["aurelis_ip"], "203.0.113.10")
        self.assertEqual(net["platforms"]["antigravity"]["ip"], "203.0.113.10")

    def test_annotate_account_egress(self) -> None:
        network = {
            "platforms": {
                "claude": {
                    "ip": "203.0.113.10",
                    "node": "个人 · 203.0.113.10",
                    "secondary": {"ip": "198.51.100.25", "port": 18925},
                },
                "gpt": {"ip": "203.0.113.10", "auth_ip_version": "IPv6"},
                "antigravity": {"ip": "203.0.113.10", "cli_ip": "203.0.113.10", "proxy": "http://127.0.0.1:17988"},
            }
        }
        platforms = {
            "claude": {
                "accounts": [
                    {"id": "company2", "name": "company2"},
                    {"id": "work", "name": "work"},
                    {"id": "main", "name": "main"},
                ]
            },
            "gpt": {"accounts": [{"id": "1", "name": "账号 42"}]},
            "antigravity": {
                "accounts": [
                    {"id": "agy07", "name": "agy07", "meta": {"mode": "isolated"}},
                ]
            },
        }
        with patch("hub.egress.binding", side_effect=[
            ("uuid", "198.51.100.25", 18925), ValueError(), ("uuid2", "203.0.113.33", 18926)
        ]):
            annotate_account_egress(platforms, network)

        c_accs = {a["id"]: a for a in platforms["claude"]["accounts"]}
        self.assertEqual(c_accs["company2"]["egress_ip"], "198.51.100.25")
        self.assertIn("固定 IP", c_accs["company2"]["egress_label"])
        self.assertIsNone(c_accs["work"]["egress_ip"])
        self.assertEqual(c_accs["work"]["egress_label"], "固定 IP 未确认 · 已阻止")
        self.assertEqual(c_accs["main"]["egress_ip"], "203.0.113.33")

        g_acc = platforms["gpt"]["accounts"][0]
        self.assertEqual(g_acc["egress_ip"], "203.0.113.10")
        self.assertIn("IPv6", g_acc["egress_label"])

        ag_acc = platforms["antigravity"]["accounts"][0]
        self.assertEqual(ag_acc["egress_ip"], "203.0.113.10")
        self.assertEqual(ag_acc["egress_label"], "独立隔离 CLI :17988")

    def test_merge_probe_prefers_live_antigravity_ip(self) -> None:
        network = {
            "platforms": {
                "claude": {"ip": "203.0.113.10", "secondary": {"ip": "198.51.100.25"}},
                "gpt": {"ip": "203.0.113.10"},
                "antigravity": {"ip": "203.0.113.10", "proxy": "http://127.0.0.1:17988"},
            }
        }
        probe = {
            "ok": True,
            "probed_at": "2026-12-16T20:30:00+00:00",
            "results": {
                "claude_main": {"ok": True, "ip": "203.0.113.10", "version": "IPv4"},
                "claude_company": {"ok": True, "ip": "198.51.100.25", "version": "IPv4"},
                "gpt_chat": {"ok": True, "ip": "203.0.113.10", "version": "IPv4"},
                "gpt_auth": {"ok": True, "ip": "2001:db8::1", "version": "IPv6"},
                "antigravity": {"ok": True, "ip": "198.51.100.25", "version": "IPv4"},
            },
        }
        merge_probe_into_network(network, probe)
        self.assertEqual(network["platforms"]["antigravity"]["ip"], "198.51.100.25")
        self.assertEqual(network["platforms"]["antigravity"]["probed_ip"], "198.51.100.25")
        self.assertEqual(network["platforms"]["gpt"]["auth_probed_ip"], "2001:db8::1")


if __name__ == "__main__":
    unittest.main()
