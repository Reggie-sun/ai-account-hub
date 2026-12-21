import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from hub.adapters.antigravity import AntigravityAdapter
from hub.store import HubStore
from hub.agy_scheduler import AgySchedulerEngine


class LoginProbeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.adapter = AntigravityAdapter(HubStore(Path(tmp.name)))
        self.adapter._save_registry({"profiles": [{"id": "personal", "mode": "default", "name": "test"}]})
        for name, value in [("_probe_scheduler", None), ("_has_isolated_state", True)]:
            mock = patch.object(self.adapter, name, return_value=value)
            mock.start()
            self.addCleanup(mock.stop)

    def test_login_failures(self):
        for message, label in [
            ('Error: could not verify saved credentials: Post "https://oauth2.googleapis.com/token": EOF', '网络异常'),
            ('dial tcp: lookup failed: no such host', '网络异常'),
            ('unrecognized output', '登录状态未知'),
            ('Error: not signed in; run agy login', '待登录授权'),
            ('oauth2: "invalid_grant"', '待登录授权'),
        ]:
            with self.subTest(message=message), patch.object(
                self.adapter, '_run_isolated_cmd', return_value=subprocess.CompletedProcess([], 1, '', message)
            ):
                snap = self.adapter.get_snapshot()
                account = snap['accounts'][0]
                auth = label == '待登录授权'
                self.assertEqual(account['status_label'], label)
                self.assertEqual(account['status'], 'logged_out' if auth else 'unknown')
                self.assertEqual(any(a.get('action_type') == 'reauth' for a in snap['alerts']), auth)
                self.assertIsNone(snap['summary']['recommended_account'])
                self.assertEqual(snap['summary']['available'], 0)
                engine = AgySchedulerEngine(self.adapter.store)
                engine.sync_accounts(snap['accounts'])
                self.assertFalse(engine.lease(strategy="session_sticky", pid=None)['ok'])

    def test_timeout_invalidates_cached_success_and_retries(self):
        ok = subprocess.CompletedProcess([], 0, 'Signed in as test@example.org', '')
        usage = subprocess.CompletedProcess([], 0, '{}', '')
        with patch.object(self.adapter, '_run_isolated_cmd', side_effect=[
            ok, usage, subprocess.TimeoutExpired('login', 18), ok, usage
        ]):
            self.assertEqual(self.adapter.get_snapshot()['summary']['available'], 1)
            failed = self.adapter.get_snapshot(force_refresh=True)
            self.assertEqual(failed['accounts'][0]['status'], 'unknown')
            self.assertEqual(self.adapter.get_snapshot()['summary']['available'], 1)


class DesktopProxyTest(unittest.TestCase):
    def test_profile_uses_desktop_proxy_before_home_isolation(self):
        from hub.adapters.antigravity import PROFILE_RUNNER

        with tempfile.TemporaryDirectory() as tmp:
            desktop = Path(tmp) / ".local/share/applications/antigravity.desktop"
            desktop.parent.mkdir(parents=True)
            desktop.write_text("Exec=agy --proxy-server=http://127.0.0.1:32123 %U\n")
            env = {"HOME": tmp, "PATH": "/usr/bin:/bin", "AI_HUB_AGY_BIN": "/usr/bin/printenv"}
            for mode in ["default", str(Path(tmp) / "seat")]:
                cmd = [str(PROFILE_RUNNER), mode, "HTTPS_PROXY", "https_proxy"]
                result = subprocess.check_output(cmd, env=env, text=True)
                self.assertEqual(result.splitlines(), ["http://127.0.0.1:32123"] * 2)
            env["https_proxy"] = "http://127.0.0.1:32124"
            self.assertEqual(subprocess.check_output(cmd, env=env, text=True).splitlines(),
                             [env["https_proxy"]] * 2)

    def test_native_login_and_gateway(self):
        from hub.launch import plan_antigravity

        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", HOME=tmp):
            desktop = Path(tmp) / ".local/share/applications/antigravity.desktop"
            desktop.parent.mkdir(parents=True)
            desktop.write_text("Exec=agy --proxy-server=http://127.0.0.1:32123 %U\n")
            login = plan_antigravity(["login", "--status"], {}, dry_run=True)
            self.assertEqual(login["env"]["HTTPS_PROXY"], "http://127.0.0.1:32123")
            self.assertIn("127.0.0.1", login["env"]["NO_PROXY"])
            override = {"HTTPS_PROXY": "http://127.0.0.1:32124"}
            usage = plan_antigravity(["usage"], override, dry_run=True)
            self.assertEqual(usage["env"]["HTTPS_PROXY"], override["HTTPS_PROXY"])
            gateway = plan_antigravity(["login"], {"AGY_LLM_GATEWAY_URL": "http://localhost"}, dry_run=True)
            self.assertNotIn("HTTPS_PROXY", gateway["env"])


    def test_ignore_untrusted_or_invalid_desktop_proxy(self):
        from hub.agy_proxy import desktop_proxy

        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", HOME=tmp):
            desktop = Path(tmp) / ".local/share/applications/antigravity.desktop"
            desktop.parent.mkdir(parents=True)
            self.assertEqual(desktop_proxy(), "")
            for url in ["http://example.org:3128", "http://127.0.0.1:65536",
                        "http://127.0.0.1:80@example.org", "socks5://127.0.0.1:1080"]:
                desktop.write_text(f"Exec=agy --proxy-server={url} %U\n")
                self.assertEqual(desktop_proxy(), "")
