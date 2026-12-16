"""Unit tests for HubStore, sanitization, and XDG autostart management."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from hub.autostart import get_autostart_status, set_autostart
from hub.models import mask_email, redact_emails_in_text, sanitize_text
from hub.store import HubStore


class TestStoreAndAutostart(unittest.TestCase):
    def test_sanitize_redacts_secrets_and_emails(self) -> None:
        raw = "auth failed Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abc and sk-ant-api03-secretvalue123456"
        clean = sanitize_text(raw)
        self.assertNotIn("eyJhbGci", clean)
        self.assertNotIn("sk-ant-api03", clean)
        self.assertIn("[已脱敏]", clean)

        redacted = redact_emails_in_text("alice.demo42@example.com — token refresh failed")
        self.assertEqual(redacted, "al***42@example.com — token refresh failed")
        self.assertNotIn("alice.demo42", redacted)

    def test_mask_email(self) -> None:
        self.assertEqual(mask_email("alice.demo42@example.com"), "al***42@example.com")
        self.assertEqual(mask_email("ab@example.com"), "a***@example.com")
        self.assertEqual(mask_email(None), "—")

    def test_store_settings_notes_and_audit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = HubStore(Path(tmp))
            s0 = store.get_settings()
            self.assertEqual(s0["theme"], "dark")
            self.assertTrue(s0["close_to_tray"])

            s1 = store.update_settings({"theme": "light", "density": "comfortable", "refresh_interval_sec": 60})
            self.assertEqual(s1["theme"], "light")
            self.assertEqual(s1["density"], "comfortable")
            self.assertEqual(s1["refresh_interval_sec"], 60)

            with self.assertRaises(ValueError):
                store.update_settings({"theme": "neon-rainbow"})

            saved = store.set_note("claude", "company2", "主力开发账号")
            self.assertEqual(saved, "主力开发账号")
            self.assertEqual(store.get_note("claude", "company2"), "主力开发账号")
            store.set_note("claude", "company2", "")
            self.assertEqual(store.get_note("claude", "company2"), "")

            store.record_audit("claude", "切换策略", detail="token sk-1234567890abcdef123456")
            logs = store.read_audit_logs(limit=10)
            self.assertEqual(len(logs), 1)
            self.assertIn("[已脱敏]", logs[0].detail)

    def test_autostart_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            desktop = Path(tmp) / "ai-account-hub.desktop"
            launcher = Path(tmp) / "ai-account-hub"

            st0 = get_autostart_status(desktop)
            self.assertFalse(st0["enabled"])

            st1 = set_autostart(True, minimized=True, path=desktop, launcher=launcher)
            self.assertTrue(st1["enabled"])
            self.assertTrue(st1["minimized"])
            self.assertTrue(desktop.is_file())
            self.assertIn("--minimized", desktop.read_text(encoding="utf-8"))

            st2 = set_autostart(False, path=desktop, launcher=launcher)
            self.assertFalse(st2["enabled"])
            self.assertFalse(desktop.exists())


if __name__ == "__main__":
    unittest.main()
