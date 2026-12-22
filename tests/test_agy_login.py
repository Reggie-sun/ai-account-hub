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

    def test_transient_network_blip_retries_once_before_failing(self):
        blip = subprocess.CompletedProcess([], 1, '', 'context deadline exceeded')
        ok = subprocess.CompletedProcess([], 0, 'Signed in as test@example.org', '')
        usage = subprocess.CompletedProcess([], 0, '{}', '')
        with (
            patch('hub.adapters.antigravity.time.sleep'),
            patch.object(self.adapter, '_run_isolated_cmd', side_effect=[blip, ok, usage]),
        ):
            snap = self.adapter.get_snapshot(force_refresh=True)
        self.assertEqual(snap['accounts'][0]['status'], 'available')
        self.assertEqual(snap['summary']['available'], 1)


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

            dbus_cmd = [str(PROFILE_RUNNER), str(Path(tmp) / "seat"), "DBUS_SESSION_BUS_ADDRESS"]
            dbus_env = {**env, "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus"}
            self.assertEqual(
                subprocess.check_output(dbus_cmd, env=dbus_env, text=True).strip(),
                f"unix:path={Path(tmp) / 'seat/run/dbus-disabled'}",
            )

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

    def test_interactive_login_records_failure_and_cleans_browser_on_success(self):
        import json
        from hub.adapters.antigravity import PROFILE_RUNNER

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            seat = root / "seat07"
            fake_agy = root / "fake-agy"
            fake_agy.write_text(
                "#!/usr/bin/env bash\n"
                "mkdir -p \"$HOME/.cache/login-chrome\"\n"
                "echo 'Waiting for sign-in to complete...'\n"
                "if [ \"${FAKE_FAIL:-0}\" = \"1\" ]; then\n"
                "  echo 'Error: no plan found for this account' >&2\n"
                "  exit 1\n"
                "fi\n"
                "echo 'Signed in as newseat@example.org.'\n"
                "exit 0\n"
            )
            fake_agy.chmod(0o755)
            env = {
                "HOME": str(root),
                "PATH": "/usr/bin:/bin",
                "AI_HUB_AGY_BIN": str(fake_agy),
                "FAKE_FAIL": "1",
            }
            fail = subprocess.run(
                [str(PROFILE_RUNNER), str(seat), "login"],
                env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
            )
            self.assertEqual(fail.returncode, 1)
            res = json.loads((seat / "last-login.json").read_text(encoding="utf-8"))
            self.assertFalse(res["ok"])
            self.assertEqual(res["exit_code"], 1)
            self.assertIn("no plan found for this account", res["summary"])
            self.assertTrue((seat / ".cache/login-chrome").is_dir())

            adapter = AntigravityAdapter(HubStore(root / "hub"))
            adapter._save_registry({
                "profiles": [{
                    "id": "agy07", "slot": 7, "name": "agy07", "alias": "agy07",
                    "email": "", "mode": "isolated", "home_dir": str(seat),
                    "enabled": True, "in_scheduler": True,
                }]
            })
            with patch.object(adapter, "_probe_scheduler", return_value=None):
                snap = adapter.get_snapshot(force_refresh=True)
            acc = snap["accounts"][0]
            self.assertEqual(acc["status"], "logged_out")
            self.assertEqual(acc["status_label"], "登录未完成")
            self.assertIn("no plan found for this account", acc["error_reason"])

            env["FAKE_FAIL"] = "0"
            ok = subprocess.run(
                [str(PROFILE_RUNNER), str(seat), "login"],
                env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
            )
            self.assertEqual(ok.returncode, 0)
            res_ok = json.loads((seat / "last-login.json").read_text(encoding="utf-8"))
            self.assertTrue(res_ok["ok"])
            self.assertFalse((seat / ".cache/login-chrome").exists())

            with (
                patch.object(adapter, "_probe_scheduler", return_value=None),
                patch.object(adapter, "_has_isolated_state", return_value=True),
                patch.object(
                    adapter,
                    "_run_isolated_cmd",
                    side_effect=[
                        subprocess.CompletedProcess([], 0, "Signed in as newseat@example.org (Google OAuth).", ""),
                        subprocess.CompletedProcess([], 0, "{}", ""),
                    ],
                ),
            ):
                snap_ok = adapter.get_snapshot(force_refresh=True, mask_emails=False)
            self.assertEqual(snap_ok["accounts"][0]["email"], "newseat@example.org")
            saved_reg = adapter._load_registry()
            self.assertEqual(saved_reg["profiles"][0]["email"], "newseat@example.org")

    def test_login_interrupted_and_in_progress_states(self):
        import json
        import os
        import signal
        import time
        from hub.adapters.antigravity import PROFILE_RUNNER

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            seat = root / "seat08"
            fake_agy = root / "fake-agy-hang"
            fake_agy.write_text(
                "#!/usr/bin/env bash\n"
                "echo 'Enter plan number (1-2, or q to cancel):'\n"
                "sleep 30\n"
            )
            fake_agy.chmod(0o755)
            env = {
                "HOME": str(root),
                "PATH": "/usr/bin:/bin",
                "AI_HUB_AGY_BIN": str(fake_agy),
            }
            proc = subprocess.Popen(
                [str(PROFILE_RUNNER), str(seat), "login"],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
            )
            try:
                deadline = time.time() + 5
                while time.time() < deadline and not (seat / "last-login.json").is_file():
                    time.sleep(0.05)
                in_prog = json.loads((seat / "last-login.json").read_text(encoding="utf-8"))
                self.assertTrue(in_prog["in_progress"])
                self.assertTrue(os.kill(in_prog["pid"], 0) is None)

                adapter = AntigravityAdapter(HubStore(root / "hub"))
                adapter._save_registry({
                    "profiles": [{
                        "id": "agy08", "slot": 8, "name": "agy08", "alias": "agy08",
                        "email": "", "mode": "isolated", "home_dir": str(seat),
                        "enabled": True, "in_scheduler": True,
                    }]
                })
                with patch.object(adapter, "_probe_scheduler", return_value=None):
                    snap_live = adapter.get_snapshot(force_refresh=True)
                self.assertEqual(snap_live["accounts"][0]["status_label"], "正在登录中")

                proc.send_signal(signal.SIGTERM)
                proc.wait(timeout=5)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=3)
                if proc.stdout:
                    proc.stdout.close()

            interrupted = json.loads((seat / "last-login.json").read_text(encoding="utf-8"))
            self.assertFalse(interrupted["ok"])
            self.assertTrue(interrupted["interrupted"])
            with patch.object(adapter, "_probe_scheduler", return_value=None):
                snap_int = adapter.get_snapshot(force_refresh=True)
            self.assertEqual(snap_int["accounts"][0]["status_label"], "登录未完成")
            self.assertIn("提前关闭", snap_int["accounts"][0]["error_reason"])

            # Dead PID with stale in_progress should also surface as interrupted/incomplete.
            (seat / "last-login.json").write_text(
                json.dumps({"in_progress": True, "pid": 99999999, "ok": None}),
                encoding="utf-8",
            )
            with patch.object(adapter, "_probe_scheduler", return_value=None):
                snap_dead = adapter.get_snapshot(force_refresh=True)
            self.assertEqual(snap_dead["accounts"][0]["status_label"], "登录未完成")
            self.assertIn("提前关闭", snap_dead["accounts"][0]["error_reason"])

    def test_xdg_open_passes_proxy_server_and_localhost_bypass(self):
        from hub.adapters.antigravity import PROJECT_ROOT

        xdg_open = PROJECT_ROOT / "scripts/agy-login-browser/xdg-open"
        text = xdg_open.read_text(encoding="utf-8")
        self.assertIn("--proxy-server=$proxy_url", text)
        self.assertIn("--proxy-bypass-list=localhost;127.0.0.1;[::1]", text)
        self.assertIn('AGY_LOGIN_SEAT_DIR', text)

    def test_login_chrome_deferred_cleanup_when_singleton_lock_alive(self):
        import os
        from hub.adapters.antigravity import PROFILE_RUNNER

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            seat = root / "seat09"
            chrome_dir = seat / ".cache/login-chrome"
            chrome_dir.mkdir(parents=True)
            # Point SingletonLock at a live short-lived child process so agy-profile moves it aside
            holder = subprocess.Popen(["/bin/sleep", "1"])
            try:
                (chrome_dir / "SingletonLock").symlink_to(f"testhost-{holder.pid}")
                fake_agy = root / "fake-agy-ok"
                fake_agy.write_text("#!/usr/bin/env bash\necho 'Signed in as seat09@example.org.'\nexit 0\n")
                fake_agy.chmod(0o755)
                env = {"HOME": str(root), "PATH": "/usr/bin:/bin", "AI_HUB_AGY_BIN": str(fake_agy)}
                ok = subprocess.run([str(PROFILE_RUNNER), str(seat), "login"], env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True)
                self.assertEqual(ok.returncode, 0)
                self.assertFalse(chrome_dir.exists())
                stale = list((seat / ".cache").glob(".login-chrome-cleanup.*"))
                self.assertEqual(len(stale), 1)
            finally:
                holder.wait(timeout=5)

    def test_account_verification_required_auto_opens_and_retries_in_pty(self):
        import json
        import os
        import pty
        import select
        import time
        from hub.adapters.antigravity import PROFILE_RUNNER

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            seat = root / "seat10"
            state_flag = root / "verified.flag"
            opened_url_file = root / "opened_verify_url.txt"

            fake_open = root / "fake-open"
            fake_open.write_text(
                f"#!/usr/bin/env bash\nprintf '%s' \"$1\" > {opened_url_file}\ntouch {state_flag}\n"
            )
            fake_open.chmod(0o755)

            verify_link = (
                "https://accounts.google.com/v3/signin/continue"
                "?plt=TESTPLT&continue=https://developers.google.com/gemini-code-assist/auth/auth_success_gemini"
            )
            fake_agy = root / "fake-agy-verify"
            fake_agy.write_text(
                "#!/usr/bin/env bash\n"
                f"if [ ! -f {state_flag} ]; then\n"
                f"  echo 'Error: Account verification is required for your personal Antigravity plan. ({verify_link})' >&2\n"
                "  exit 1\n"
                "fi\n"
                "echo 'Signed in as verifieduser@gmail.com.'\n"
                "exit 0\n"
            )
            fake_agy.chmod(0o755)

            # 1) Non-interactive run records verify_url and friendly UI label
            non_tty = subprocess.run(
                [str(PROFILE_RUNNER), str(seat), "login"],
                env={"HOME": str(root), "PATH": "/usr/bin:/bin", "AI_HUB_AGY_BIN": str(fake_agy)},
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
            )
            self.assertEqual(non_tty.returncode, 1)
            meta = json.loads((seat / "last-login.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["verify_url"], verify_link)

            adapter = AntigravityAdapter(HubStore(root / "hub"))
            adapter._save_registry({
                "profiles": [{
                    "id": "agy10", "slot": 10, "name": "agy10", "alias": "agy10",
                    "email": "", "mode": "isolated", "home_dir": str(seat),
                    "enabled": True, "in_scheduler": True,
                }]
            })
            with patch.object(adapter, "_probe_scheduler", return_value=None):
                snap = adapter.get_snapshot(force_refresh=True)
            self.assertEqual(snap["accounts"][0]["status_label"], "需验证 Google 账号")
            self.assertIn("Google 账号验证", snap["accounts"][0]["error_reason"])

            # 2) Interactive PTY run auto-opens verify_url, waits for Enter, and succeeds
            import fcntl
            import termios

            def _ctty():
                os.setsid()
                fcntl.ioctl(0, termios.TIOCSCTTY, 0)

            mfd, sfd = pty.openpty()
            proc = subprocess.Popen(
                [str(PROFILE_RUNNER), str(seat), "login"],
                stdin=sfd,
                stdout=sfd,
                stderr=sfd,
                env={
                    "HOME": str(root),
                    "PATH": "/usr/bin:/bin",
                    "AI_HUB_AGY_BIN": str(fake_agy),
                    "AGY_VERIFY_BROWSER_OPEN": str(fake_open),
                },
                close_fds=True,
                preexec_fn=_ctty,
            )
            os.close(sfd)
            buf = b""
            pressed_enter = False
            try:
                t0 = time.time()
                while time.time() - t0 < 10:
                    r, _, _ = select.select([mfd], [], [], 0.1)
                    if r:
                        try:
                            chunk = os.read(mfd, 4096)
                            if not chunk:
                                break
                            buf += chunk
                        except OSError:
                            break
                    if not pressed_enter and "回车键" in buf.decode("utf-8", errors="ignore"):
                        os.write(mfd, b"\n")
                        pressed_enter = True
                    if proc.poll() is not None and not r:
                        break
            finally:
                os.close(mfd)
                if proc.poll() is None:
                    proc.kill()
                rc = proc.wait(timeout=5)

            self.assertTrue(pressed_enter)
            self.assertEqual(rc, 0)
            self.assertEqual(opened_url_file.read_text(encoding="utf-8"), verify_link)
            final_meta = json.loads((seat / "last-login.json").read_text(encoding="utf-8"))
            self.assertTrue(final_meta["ok"])

    def test_standalone_desktop_unified_token_auto_syncs_to_cli_seat(self):
        from hub.adapters.antigravity import PROFILE_RUNNER

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            seat = root / "seat11"
            (seat / ".gemini").mkdir(parents=True)
            standalone = seat / ".gemini/jetski-standalone-oauth-token-unified"
            standalone.write_text('{"unified_dummy": true}', encoding="utf-8")
            standalone.chmod(0o600)

            fake_agy = root / "fake-agy-check"
            fake_agy.write_text(
                "#!/usr/bin/env bash\n"
                "test -f \"$HOME/.gemini/antigravity-cli/antigravity-oauth-token-unified\"\n"
                "echo 'Signed in as exampleuser@gmail.com (Google OAuth).'\n"
            )
            fake_agy.chmod(0o755)
            out = subprocess.check_output(
                [str(PROFILE_RUNNER), str(seat), "login", "--status"],
                env={"HOME": str(root), "PATH": "/usr/bin:/bin", "AI_HUB_AGY_BIN": str(fake_agy)},
                text=True,
            )
            self.assertIn("exampleuser@gmail.com", out)
            cli_tok = seat / ".gemini/antigravity-cli/antigravity-oauth-token-unified"
            self.assertTrue(cli_tok.is_file())
            self.assertEqual(cli_tok.stat().st_mode & 0o777, 0o600)

            adapter = AntigravityAdapter(HubStore(root / "hub"))
            adapter._save_registry({
                "profiles": [{
                    "id": "agy07", "slot": 7, "name": "agy07", "alias": "agy07",
                    "email": "", "plan": "Gemini Team Standard", "mode": "isolated",
                    "home_dir": str(seat), "enabled": True, "in_scheduler": True,
                }]
            })
            with (
                patch.object(adapter, "_probe_scheduler", return_value=None),
                patch.object(
                    adapter,
                    "_run_isolated_cmd",
                    side_effect=[
                        subprocess.CompletedProcess([], 0, "Signed in as exampleuser@gmail.com (Google OAuth).", ""),
                        subprocess.CompletedProcess([], 0, "{}", ""),
                    ],
                ),
            ):
                snap = adapter.get_snapshot(force_refresh=True, mask_emails=False)
            self.assertEqual(snap["accounts"][0]["email"], "exampleuser@gmail.com")
            self.assertEqual(snap["accounts"][0]["plan"], "Google Personal")
