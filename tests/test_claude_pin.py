import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4
from hub import claude_pin as pin


class BindingTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        home = Path(d.name)
        self.config = home / "config.yaml"
        self.config.write_bytes(b"fixed")
        self.uid = str(uuid4())
        self.alias = home / ".local/share/ccam/profiles/alias/.claude.json"
        self.alias.parent.mkdir(parents=True)
        self.alias.write_text(json.dumps({"oauthAccount": {"accountUuid": self.uid}}))
        db = {"aliases": {"alias": self.uid}, "accounts": {self.uid: "company"},
              "routes": {"company": {"ip": "192.0.2.1", "config_sha256": hashlib.sha256(b"fixed").hexdigest()}}}
        (home / "db").write_text(json.dumps(db))
        ctx = patch.multiple(pin, HOME=home, ROOT=home, PINS=home/"db", ROUTES={"company": (18925, home)})
        ctx.start()
        self.addCleanup(ctx.stop)

    def test_ip_mismatch_and_down_never_fall_back(self):
        for value in ["192.0.2.2", OSError()]:
            with patch.object(pin, "probe", side_effect=[value]) as probe:
                with self.assertRaises((pin.PinError, OSError)):
                    pin.resolve("alias")
                probe.assert_called_once_with(18925)
                self.assertFalse(pin.last_check(self.uid, "192.0.2.1")[0])

    def test_config_and_identity_changes_block(self):
        with patch.object(pin, "probe") as probe:
            self.config.write_bytes(b"changed")
            with self.assertRaises(pin.PinError):
                pin.resolve("alias")
            self.config.write_bytes(b"fixed")
            self.alias.write_text(json.dumps({"oauthAccount": {"accountUuid": str(uuid4())}}))
            with self.assertRaises(pin.PinError):
                pin.resolve("alias")
            probe.assert_not_called()

    def test_renamed_identity_retains_ip(self):
        self.alias.parent.rename(self.alias.parent.with_name("renamed"))
        with patch.object(pin, "probe", return_value="192.0.2.1"):
            self.assertEqual(pin.resolve("renamed"), (self.uid, "http://127.0.0.1:18925"))

    def test_unknown_and_browser_fail_closed(self):
        with patch.object(pin.subprocess, "Popen") as spawn:
            with self.assertRaises(OSError):
                pin.browser("company_unknown", "https://claude.ai/login")
            with self.assertRaises(pin.PinError):
                pin.browser("alias", "https://claude.ai.example.com")
            spawn.assert_not_called()
