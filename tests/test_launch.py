"""Unit tests for the hub launcher (`ai-hub-launch`): offline, no model requests."""

from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from hub import claude_guard, launch
from hub.launch import (
    EX_CONFIG,
    EX_TEMPFAIL,
    EX_UNAVAILABLE,
    EX_USAGE,
    LaunchError,
    agy_passthrough_reason,
    claude_env,
    claude_passthrough_reason,
    codex_passthrough_reason,
    cu_conflicting_args,
    ensure_pool_config_dir,
    parse_cli,
    plan_antigravity,
    plan_claude,
    plan_codex,
)
from hub.launch import claude_guard_failures as real_claude_guard_failures
from hub.launch import claude_guard_stale_note as real_claude_guard_stale_note
from hub.launch import claude_launcher_loop as real_claude_launcher_loop


def _profile(name: str, state: str = "eligible", enabled: bool = True, kind: str = "oauth") -> dict:
    return {"id": name, "name": name, "kind": kind, "state": state, "enabled": enabled}


class PoolConfigDirTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        base = Path(self._tmp.name)
        self.ccam = base / "ccam"
        default = self.ccam / "groups/default"
        (default / "skills").mkdir(parents=True)
        (default / "projects").mkdir()
        (default / "history.jsonl").write_text("", encoding="utf-8")
        official = self.ccam / "groups/official"
        official.mkdir(parents=True)
        (official / "settings.json").write_text("{}", encoding="utf-8")
        profile = self.ccam / "profiles/company2"
        profile.mkdir(parents=True)
        (profile / ".credentials.json").write_text('{"claudeAiOauth": {}}', encoding="utf-8")
        self.source = profile / ".claude.json"
        self.source.write_text(
            json.dumps({"oauthAccount": {"accountUuid": "x"}, "mcpServers": {"agent-bridge": {"command": "node"}}}),
            encoding="utf-8",
        )
        self.root = base / "pool"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_builds_shared_links_and_mcp_without_credentials(self) -> None:
        root = ensure_pool_config_dir(self.root, self.ccam)
        self.assertTrue((root / "skills").is_symlink())
        self.assertEqual((root / "settings.json").resolve(), (self.ccam / "groups/official/settings.json").resolve())
        self.assertFalse((root / "keybindings.json").exists())  # missing source is skipped
        self.assertFalse((root / ".credentials.json").exists())
        state = json.loads((root / ".claude.json").read_text(encoding="utf-8"))
        self.assertNotIn("oauthAccount", state)
        self.assertEqual(state["mcpServers"], {"agent-bridge": {"command": "node"}})
        self.assertTrue(state["hasCompletedOnboarding"])

    def test_resyncs_mcp_servers_and_keeps_other_state(self) -> None:
        ensure_pool_config_dir(self.root, self.ccam)
        state_path = self.root / ".claude.json"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["numStartups"] = 3
        state_path.write_text(json.dumps(state), encoding="utf-8")
        self.source.write_text(json.dumps({"mcpServers": {"new": {"command": "x"}}}), encoding="utf-8")
        ensure_pool_config_dir(self.root, self.ccam)
        state = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertEqual(state["mcpServers"], {"new": {"command": "x"}})
        self.assertEqual(state["numStartups"], 3)

    def test_refuses_when_credentials_appear(self) -> None:
        ensure_pool_config_dir(self.root, self.ccam)
        (self.root / ".credentials.json").write_text("{}", encoding="utf-8")
        with self.assertRaises(LaunchError) as ctx:
            ensure_pool_config_dir(self.root, self.ccam)
        self.assertEqual(ctx.exception.code, EX_CONFIG)

    def test_refuses_when_oauth_account_appears(self) -> None:
        ensure_pool_config_dir(self.root, self.ccam)
        (self.root / ".claude.json").write_text(json.dumps({"oauthAccount": {}}), encoding="utf-8")
        with self.assertRaises(LaunchError) as ctx:
            ensure_pool_config_dir(self.root, self.ccam)
        self.assertEqual(ctx.exception.code, EX_CONFIG)

    def test_refuses_primary_api_key_and_dangling_credentials_link(self) -> None:
        ensure_pool_config_dir(self.root, self.ccam)
        state_path = self.root / ".claude.json"
        state_path.write_text(json.dumps({"primaryApiKey": "x"}), encoding="utf-8")
        with self.assertRaises(LaunchError) as ctx:
            ensure_pool_config_dir(self.root, self.ccam)
        self.assertEqual(ctx.exception.code, EX_CONFIG)
        state_path.write_text("{}", encoding="utf-8")
        (self.root / ".credentials.json").symlink_to(self.root / "missing-target")
        with self.assertRaises(LaunchError) as ctx:
            ensure_pool_config_dir(self.root, self.ccam)
        self.assertEqual(ctx.exception.code, EX_CONFIG)

    def test_unparsable_state_is_never_overwritten(self) -> None:
        ensure_pool_config_dir(self.root, self.ccam)
        state_path = self.root / ".claude.json"
        for broken in ('{"numStartups": 3,', "[1, 2]"):
            state_path.write_text(broken, encoding="utf-8")
            with self.assertRaises(LaunchError) as ctx:
                ensure_pool_config_dir(self.root, self.ccam)
            self.assertEqual(ctx.exception.code, EX_CONFIG)
            self.assertEqual(state_path.read_text(encoding="utf-8"), broken)
        self.assertEqual([p.name for p in self.root.iterdir() if p.name.endswith(".hub-tmp")], [])

    def test_unchanged_state_is_not_rewritten(self) -> None:
        ensure_pool_config_dir(self.root, self.ccam)
        state_path = self.root / ".claude.json"
        os.utime(state_path, (1_000_000, 1_000_000))
        ensure_pool_config_dir(self.root, self.ccam)
        self.assertEqual(state_path.stat().st_mtime, 1_000_000)

    def test_read_only_mode_writes_nothing(self) -> None:
        self.assertEqual(ensure_pool_config_dir(self.root, self.ccam, write=False), self.root)
        self.assertFalse(self.root.exists())
        ensure_pool_config_dir(self.root, self.ccam)
        (self.root / "skills").unlink()
        self.source.write_text(json.dumps({"mcpServers": {"new": {"command": "x"}}}), encoding="utf-8")
        before = (self.root / ".claude.json").read_text(encoding="utf-8")
        ensure_pool_config_dir(self.root, self.ccam, write=False)
        self.assertFalse(os.path.lexists(self.root / "skills"))
        self.assertEqual((self.root / ".claude.json").read_text(encoding="utf-8"), before)

    def test_concurrent_symlink_creation_is_tolerated(self) -> None:
        real_symlink = Path.symlink_to

        def racing_symlink(dst: Path, src: Path, *a, **kw) -> None:
            real_symlink(dst, src, *a, **kw)
            raise FileExistsError(str(dst))

        with patch.object(Path, "symlink_to", racing_symlink):
            ensure_pool_config_dir(self.root, self.ccam)
        self.assertTrue((self.root / "skills").is_symlink())


class ClaudePlanTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.pool = Path(self._tmp.name) / "pool"
        patches = [
            patch.object(launch, "POOL_CONFIG_DIR", self.pool),
            patch.object(launch, "CCAM_ROOT", Path(self._tmp.name) / "ccam"),
            patch.object(claude_guard, "ensure_no_ipv6_lib", return_value=None),
            patch.object(launch, "claude_guard_failures", return_value=[]),
            patch.object(launch, "claude_guard_stale_note", return_value=None),
            patch.object(launch, "claude_launcher_loop", return_value=None),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_env_strips_direct_credentials_and_pins_pool_dir(self) -> None:
        env = claude_env(
            {
                "PATH": "/usr/bin",
                "ANTHROPIC_BASE_URL": "http://x",
                "ANTHROPIC_AUTH_TOKEN": "t",
                "CLAUDE_CODE_OAUTH_TOKEN": "t",
                "CCAM_RELAY": "1",
                "KEEP": "1",
            },
            self.pool,
        )
        self.assertFalse([k for k in env if k.startswith(("ANTHROPIC_", "CLAUDE_CODE_OAUTH_"))])
        self.assertNotIn("CCAM_RELAY", env)
        self.assertEqual(env["CLAUDE_CONFIG_DIR"], str(self.pool))
        if claude_guard.CU_BIN_DIR.is_dir():
            self.assertTrue(env["PATH"].startswith(str(claude_guard.CU_BIN_DIR) + ":"))
        self.assertEqual(env["KEEP"], "1")
        # Same hardening as the GUI's cu-distribute launch.
        self.assertEqual(env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"], "1")
        self.assertEqual(env["DISABLE_AUTOUPDATER"], "1")
        self.assertEqual(env["LANG"], "en_US.UTF-8")
        self.assertIn("--dns-result-order=ipv4first", env["NODE_OPTIONS"])
        self.assertFalse(self.pool.exists())  # the given dir is used as-is, nothing is created

    def test_passthrough_matrix(self) -> None:
        cases = [
            # (args, passthrough?)
            (["auth", "status"], True),
            (["mcp", "list"], True),
            (["update"], True),
            (["doctor"], True),
            (["setup-token"], True),
            (["--version"], True),
            (["-v"], True),
            (["--help"], True),
            (["-h"], True),
            ([], False),
            (["-p", "update"], False),
            (["--model", "doctor"], False),
            (["-p", "login"], False),
            (["-p", "x", "--version"], False),
            (["--version", "-p", "x"], False),
            (["--resume", "auth"], False),
            (["hello", "update"], False),
            (["--", "auth"], False),
            # The bash `claude` function / --yolo add --dangerously-skip-permissions: it must not hide these.
            (["--dangerously-skip-permissions", "--help"], True),
            (["--dangerously-skip-permissions", "-v"], True),
            (["--version", "--dangerously-skip-permissions"], True),
            (["--dangerously-skip-permissions", "auth", "status"], True),
            (["--dangerously-skip-permissions"], False),
            (["--dangerously-skip-permissions", "-p", "x"], False),
            (["--dangerously-skip-permissions", "-p", "update"], False),
        ]
        for args, expected in cases:
            self.assertEqual(claude_passthrough_reason(args) is not None, expected, args)

    def test_passthrough_plan_uses_original_launcher(self) -> None:
        env = {"PATH": "/usr/bin", "CLAUDE_CONFIG_DIR": str(self.pool), "ANTHROPIC_BASE_URL": "https://example"}
        plan = plan_claude(["auth", "status"], env, dry_run=False, stdout_tty=True)
        self.assertEqual(plan["argv"], [str(launch.CCAM_BIN), "run", "company2", "--", "auth", "status"])
        self.assertNotIn("CLAUDE_CONFIG_DIR", plan["env"])
        self.assertFalse(self.pool.exists())

    def test_passthrough_drops_skip_permissions_and_cu_routing(self) -> None:
        env = {
            "PATH": "/usr/bin",
            "CLAUDE_CONFIG_DIR": str(self.pool),
            "ANTHROPIC_BASE_URL": launch.CU_BASE_URL,
            "ANTHROPIC_AUTH_TOKEN": "pool-token",
            "ANTHROPIC_DEFAULT_OPUS_MODEL_NAME": "x",
            "CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY": "1",
            "_CLAUDE_CODE_ASSUME_FIRST_PARTY_BASE_URL": "1",
            launch.CU_LAUNCH_PID_ENV: "123",
            "KEEP": "1",
        }
        plan = plan_claude(["--dangerously-skip-permissions", "--help"], env, dry_run=False, stdout_tty=True)
        self.assertEqual(plan["argv"][-2:], ["--", "--help"])
        self.assertEqual(
            sorted(plan["env"]), ["KEEP", "PATH"], "CU routing, pool dir and launch marker are not inherited"
        )
        foreign = {"PATH": "/usr/bin", "ANTHROPIC_BASE_URL": "https://example", "ANTHROPIC_AUTH_TOKEN": "t"}
        plan = plan_claude(["auth", "status"], foreign, dry_run=False, stdout_tty=True)
        self.assertEqual(plan["env"]["ANTHROPIC_BASE_URL"], "https://example")  # not ours to clear

    def test_recursion_through_cu_is_refused(self) -> None:
        # Same process re-entering (cu exec'd a `claude` that resolved back to the wrapper).
        with patch.object(launch, "ensure_service") as ensure:
            with self.assertRaises(LaunchError) as ctx:
                plan_claude([], {launch.CU_LAUNCH_PID_ENV: str(os.getpid())}, dry_run=False, stdout_tty=True)
        self.assertEqual(ctx.exception.code, EX_UNAVAILABLE)
        ensure.assert_not_called()
        # A user nesting `claude` inside a pool session runs in another process: allowed, marker renewed.
        nested = {"PATH": "/usr/bin", "ANTHROPIC_BASE_URL": launch.CU_BASE_URL, launch.CU_LAUNCH_PID_ENV: "1"}
        with (
            patch.object(launch, "ensure_service", return_value=True),
            patch.object(launch, "fetch_cu_profiles", return_value=[_profile("a")]),
            patch.object(launch.shutil, "which", return_value="/opt/cu/bin/cu"),
        ):
            plan = plan_claude(["-p", "hi"], nested, dry_run=False, stdout_tty=True)
        self.assertEqual(plan["env"][launch.CU_LAUNCH_PID_ENV], str(os.getpid()))
        # `claude` on the pool PATH resolving to a launcher script is refused before exec.
        with (
            patch.object(launch, "ensure_service", return_value=True),
            patch.object(launch, "fetch_cu_profiles", return_value=[_profile("a")]),
            patch.object(launch.shutil, "which", return_value="/opt/cu/bin/cu"),
            patch.object(launch, "claude_launcher_loop", return_value="号池 PATH 中的 claude 解析到了转交脚本"),
        ):
            with self.assertRaises(LaunchError) as ctx:
                plan_claude([], {"PATH": "/usr/bin"}, dry_run=False, stdout_tty=True)
        self.assertEqual(ctx.exception.code, EX_UNAVAILABLE)

    def test_launcher_loop_detection(self) -> None:
        bin_dir = Path(self._tmp.name) / "bin"
        bin_dir.mkdir()
        claude = bin_dir / "claude"
        claude.write_text('#!/bin/bash\nexec "$HOME/.local/bin/ai-hub-launch" claude -- "$@"\n', encoding="utf-8")
        claude.chmod(0o755)
        self.assertIn("ai-hub-launch", real_claude_launcher_loop(str(bin_dir)))
        claude.write_bytes(b"\x7fELF real claude")
        self.assertIsNone(real_claude_launcher_loop(str(bin_dir)))
        with patch.object(launch, "CLAUDE_WRAPPER", claude):
            self.assertIn("转交脚本", real_claude_launcher_loop(str(bin_dir)))
        self.assertIn("找不到", real_claude_launcher_loop(str(Path(self._tmp.name) / "empty")))

    def test_guard_cache_stale_note(self) -> None:
        cache = Path(self._tmp.name) / "last-check.txt"
        cache.write_text("x", encoding="utf-8")
        os.utime(cache, (1_000_000, 1_000_000))
        with (
            patch.object(claude_guard, "SWITCHER_LAST_CHECK", cache),
            patch("hub.store.HubStore") as store,
        ):
            store.return_value.get_settings.return_value = {"claude_guard_enabled": True}
            self.assertIn("31 分钟", real_claude_guard_stale_note(now=1_000_000 + 31 * 60))
            self.assertIsNone(real_claude_guard_stale_note(now=1_000_000 + 29 * 60))
            store.return_value.get_settings.return_value = {"claude_guard_enabled": False}
            self.assertIsNone(real_claude_guard_stale_note(now=1_000_000 + 99 * 60))

    def test_cu_profiles_fetch_ignores_proxy_env(self) -> None:
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import threading

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                body = json.dumps({"profiles": [_profile("a")]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args) -> None:
                pass

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        dead_proxy = {"http_proxy": "http://127.0.0.1:9", "HTTP_PROXY": "http://127.0.0.1:9", "no_proxy": "", "NO_PROXY": ""}
        with patch.dict(os.environ, dead_proxy):
            self.assertEqual(launch.fetch_cu_profiles(srv.server_address[1])[0]["id"], "a")

    def test_foreign_base_url_is_refused_not_cleared(self) -> None:
        with patch.object(launch, "ensure_service") as ensure:
            for url in ("https://example", "http://127.0.0.1:4317/", "http://localhost:4317"):
                with self.assertRaises(LaunchError) as ctx:
                    plan_claude([], {"ANTHROPIC_BASE_URL": url}, dry_run=False, stdout_tty=True)
                self.assertEqual(ctx.exception.code, EX_USAGE, url)
        ensure.assert_not_called()
        with (
            patch.object(launch, "ensure_service", return_value=True),
            patch.object(launch, "fetch_cu_profiles", return_value=[_profile("a")]),
            patch.object(launch.shutil, "which", return_value="/opt/cu/bin/cu"),
        ):
            plan = plan_claude([], {"ANTHROPIC_BASE_URL": launch.CU_BASE_URL}, dry_run=False, stdout_tty=True)
        self.assertNotIn("ANTHROPIC_BASE_URL", plan["env"])

    def test_missing_cu_returns_69(self) -> None:
        with (
            patch.object(launch, "ensure_service", return_value=True),
            patch.object(launch, "fetch_cu_profiles", return_value=[_profile("a")]),
            patch.object(launch.shutil, "which", return_value=None),
        ):
            with self.assertRaises(LaunchError) as ctx:
                plan_claude([], {"PATH": "/usr/bin"}, dry_run=False, stdout_tty=True)
        self.assertEqual(ctx.exception.code, EX_UNAVAILABLE)

    def test_guard_failure_returns_69(self) -> None:
        with (
            patch.object(launch, "ensure_service", return_value=True),
            patch.object(launch, "fetch_cu_profiles", return_value=[_profile("a")]),
            patch.object(launch, "claude_guard_failures", return_value=["DNS: 泄漏"]),
        ):
            with self.assertRaises(LaunchError) as ctx:
                plan_claude([], {"PATH": "/usr/bin"}, dry_run=False, stdout_tty=True)
        self.assertEqual(ctx.exception.code, EX_UNAVAILABLE)
        self.assertIn("DNS: 泄漏", str(ctx.exception))

    def test_guard_respects_setting(self) -> None:
        class FakeStore:
            def __init__(self, enabled: bool) -> None:
                self.enabled = enabled

            def get_settings(self) -> dict:
                return {"claude_guard_enabled": self.enabled}

        failing = {"status": "fail", "critical_failures": ["WebRTC: x"]}
        with (
            patch("hub.store.HubStore", return_value=FakeStore(False)),
            patch.object(claude_guard, "collect_guard_status", return_value=failing) as collect,
        ):
            self.assertEqual(real_claude_guard_failures(), [])
        collect.assert_not_called()
        with (
            patch("hub.store.HubStore", return_value=FakeStore(True)),
            patch.object(claude_guard, "collect_guard_status", return_value=failing) as collect,
        ):
            # WebRTC is a browser-only leak check: it never gates the CLI.
            self.assertEqual(real_claude_guard_failures(), [])
        self.assertFalse(collect.call_args.kwargs["live"])
        mixed = {"status": "fail", "critical_failures": ["WebRTC: x", "DNS: 泄漏"]}
        with (
            patch("hub.store.HubStore", return_value=FakeStore(True)),
            patch.object(claude_guard, "collect_guard_status", return_value=mixed),
        ):
            self.assertEqual(real_claude_guard_failures(), ["DNS: 泄漏"])

    def test_backend_down_returns_69_without_fallback(self) -> None:
        with patch.object(launch, "ensure_service", return_value=False):
            with self.assertRaises(LaunchError) as ctx:
                plan_claude(["-p", "hi"], {"PATH": "/usr/bin"}, dry_run=False, stdout_tty=True)
        self.assertEqual(ctx.exception.code, EX_UNAVAILABLE)
        self.assertIn("CCAM_PROFILE", str(ctx.exception))

    def test_no_healthy_account_returns_75(self) -> None:
        profiles = [_profile("a", "auth_invalid"), _profile("b", "draining"), _profile("c", kind="api_key")]
        with (
            patch.object(launch, "ensure_service", return_value=True),
            patch.object(launch, "fetch_cu_profiles", return_value=profiles),
        ):
            with self.assertRaises(LaunchError) as ctx:
                plan_claude([], {"PATH": "/usr/bin"}, dry_run=False, stdout_tty=True)
        self.assertEqual(ctx.exception.code, EX_TEMPFAIL)

    def test_single_healthy_account_notice_and_cu_argv(self) -> None:
        with (
            patch.object(launch, "ensure_service", return_value=True),
            patch.object(launch, "fetch_cu_profiles", return_value=[_profile("only"), _profile("off", enabled=False)]),
            patch.object(launch.shutil, "which", return_value="/opt/cu/bin/cu"),
        ):
            plan = plan_claude(["--resume", "--model", "opus"], {"PATH": "/usr/bin"}, dry_run=False, stdout_tty=True)
        self.assertIn("只有 1 个健康账号", plan["notice"])
        self.assertEqual(plan["env"]["DISABLE_AUTOUPDATER"], "1")
        self.assertEqual(plan["argv"], ["/opt/cu/bin/cu", "code", "--distribute", "--resume", "--model", "opus"])
        self.assertEqual(plan["env"]["CLAUDE_CONFIG_DIR"], str(self.pool))
        self.assertFalse((self.pool / ".credentials.json").exists())

    def test_non_tty_stdout_uses_banner_shim(self) -> None:
        with (
            patch.object(launch, "ensure_service", return_value=True),
            patch.object(launch, "fetch_cu_profiles", return_value=[_profile("a"), _profile("b")]),
            patch.object(launch.shutil, "which", return_value="/opt/cu/bin/cu"),
        ):
            plan = plan_claude(["-p", "hi"], {"PATH": "/usr/bin"}, dry_run=False, stdout_tty=False)
        self.assertIsNone(plan["notice"])
        self.assertEqual(plan["argv"][1:3], ["-I", "-c"])
        self.assertEqual(plan["argv"][4:], ["code", "--distribute", "-p", "hi"])

    def test_dry_run_does_not_start_backend(self) -> None:
        with (
            patch.object(launch, "probe_tcp", return_value=False),
            patch.object(launch, "ensure_service") as ensure,
        ):
            plan = plan_claude([], {"PATH": "/usr/bin"}, dry_run=True, stdout_tty=True)
        ensure.assert_not_called()
        self.assertEqual(plan["config_dir"], str(self.pool))
        self.assertNotIn("argv", plan)
        self.assertFalse(self.pool.exists())  # dry-run is a read-only preview
        with (
            patch.object(launch, "probe_tcp", return_value=True),
            patch.object(launch, "fetch_cu_profiles", return_value=[_profile("a")]),
            patch.object(launch, "claude_guard_failures") as guard,
        ):
            plan = plan_claude([], {"PATH": "/usr/bin"}, dry_run=True, stdout_tty=True)
        guard.assert_not_called()
        self.assertNotIn("argv", plan)
        self.assertFalse(self.pool.exists())

    def test_cu_option_collisions_rejected(self) -> None:
        self.assertEqual(cu_conflicting_args(["--profile", "x"]), ["--profile"])
        self.assertEqual(cu_conflicting_args(["--port=1", "-h"]), ["--port=1", "-h"])
        self.assertEqual(cu_conflicting_args(["--handle-uri", "claude-cli://x", "--dangerously-skip-permissions"]), [])
        self.assertEqual(cu_conflicting_args(["-p", "--", "--profile"]), [])
        with self.assertRaises(LaunchError) as ctx:
            plan_claude(["--distribute"], {}, dry_run=True, stdout_tty=True)
        self.assertEqual(ctx.exception.code, EX_USAGE)


class CodexPlanTests(unittest.TestCase):
    def test_passthrough_matrix(self) -> None:
        cases = {
            ("--no-daemon", "-c", 'model_provider="gcam"', "resume"): "GCAM",
            ("login",): "login",
            ("app-server",): "app-server",
            ("mcp", "list"): "mcp",
            ("--version",): "--version",
            ("-p", "work"): "-p",
            ("--profile=work",): "--profile",
            ("--remote", "ws://x"): "--remote",
            ("--oss",): "--oss",
            ("-c", "model_provider=x"): "model_provider",
            ("--config=openai_base_url=http://x",): "openai_base_url",
            ("-m", "gpt", "update"): "update",
        }
        for args, needle in cases.items():
            reason = codex_passthrough_reason(list(args), {})
            self.assertIsNotNone(reason, args)
            self.assertIn(needle, reason, args)
        self.assertIn("CODEX_HOME", codex_passthrough_reason([], {"CODEX_HOME": "/tmp/x"}))

    def test_pool_cases(self) -> None:
        for args in ([], ["resume", "--last"], ["fork", "abc"], ["exec", "hi"], ["-m", "login"], ["-c", "model=x"], ["--", "-p"]):
            self.assertIsNone(codex_passthrough_reason(args, {}), args)

    def test_plan_routes(self) -> None:
        plan = plan_codex(["login"], {"PATH": "/usr/bin"}, dry_run=False)
        self.assertEqual(plan["argv"], ["python3", str(launch.CODEX_PROXY), "login"])
        with (
            patch.object(launch, "codex_usable_accounts", return_value=[{"number": 1}]),
            patch.object(launch, "probe_tcp", return_value=True),
            patch.object(launch.shutil, "which", return_value="/home/u/.local/bin/gud"),
        ):
            plan = plan_codex(["resume", "--last"], {"PATH": "/usr/bin"}, dry_run=False)
        self.assertEqual(plan["argv"], ["/home/u/.local/bin/gud", "resume", "--last"])
        self.assertIn("只有 1 个", plan["notice"])
        with patch.object(launch, "codex_usable_accounts", return_value=[]):
            with self.assertRaises(LaunchError) as ctx:
                plan_codex([], {}, dry_run=False)
        self.assertEqual(ctx.exception.code, EX_TEMPFAIL)


class AntigravityPlanTests(unittest.TestCase):
    def test_passthrough(self) -> None:
        self.assertIsNotNone(agy_passthrough_reason([], {"AGY_LLM_GATEWAY_URL": "http://x"}))
        cases = [
            (["login"], True),
            (["logout"], True),
            (["models"], True),
            (["usage", "--json"], True),
            (["update"], True),
            (["changelog"], True),
            (["--help"], True),
            (["--version"], True),
            (["-v"], True),
            ([], False),
            (["-p", "hi"], False),
            (["-p", "login"], False),
            (["--model", "usage"], False),
            (["-p", "x", "--version"], False),
            (["--help", "-p", "x"], False),
            (["hello", "login"], False),
            (["mcp", "list"], True),
            (["plugins"], True),
            (["conversations", "list"], True),
            (["server", "start"], True),
            (["acp"], True),
            (["remote-control", "status"], True),
            (["mic-serve"], True),
            (["agentview"], True),
            (["-p", "mcp"], False),
        ]
        for args, expected in cases:
            self.assertEqual(agy_passthrough_reason(args, {}) is not None, expected, args)

    def test_passthrough_disables_auto_update_except_update(self) -> None:
        self.assertEqual(plan_antigravity(["models"], {}, dry_run=False)["env"][launch.AGY_NO_AUTO_UPDATE_ENV], "1")
        self.assertNotIn(launch.AGY_NO_AUTO_UPDATE_ENV, plan_antigravity(["update"], {}, dry_run=False)["env"])
        inherited = {launch.AGY_NO_AUTO_UPDATE_ENV: "1"}
        self.assertNotIn(launch.AGY_NO_AUTO_UPDATE_ENV, plan_antigravity(["update"], inherited, dry_run=False)["env"])

    def test_resume_request_parsing(self) -> None:
        cases = [
            (["--conversation", "abc"], ("conversation", "abc")),
            (["--conversation=abc", "-p", "x"], ("conversation", "abc")),
            (["-r", "abc"], ("conversation", "abc")),
            (["--model", "m", "--resume", "abc"], ("conversation", "abc")),
            (["-r"], ("conversation", None)),
            (["-c"], ("continue", None)),
            (["--continue", "-p", "x"], ("continue", None)),
            (["--continue=false"], None),
            (["-p", "-c"], None),  # value of -p, not the flag
            (["-p", "x"], None),
            (["hello", "-c"], None),
            (["--", "-c"], None),
            ([], None),
            # Go flag parsing: one or two dashes name the same flag.
            (["-continue"], ("continue", None)),
            (["--c"], ("continue", None)),
            (["-model", "x", "-c"], ("continue", None)),
            (["-conversation", "abc"], ("conversation", "abc")),
            (["-resume=abc"], ("conversation", "abc")),
            (["-c=f"], None),
        ]
        for args, expected in cases:
            self.assertEqual(launch.agy_resume_request(args), expected, args)

    def _seats(self, tmp: Path) -> list[tuple[str, Path]]:
        import sqlite3

        seats = []
        for sid, conv, summaries in (
            ("personal", "c-personal", [('["file:///w/a"]', "2026-12-20 10:00:00.1+00:00"), ('["file:///w/b"]', "2026-12-20 12:00:00+00:00")]),
            ("agy01", "c-team", [('["file:///w/a", "file:///w/x"]', "2026-12-20 11:00:00.25+00:00"), ("not json", "2027-01-01 00:00:00+00:00")]),
            ("agy02", None, None),
        ):
            cli = tmp / sid / ".gemini/antigravity-cli"
            (cli / "conversations").mkdir(parents=True)
            if conv:
                (cli / "conversations" / f"{conv}.db").write_bytes(b"")
            if summaries is not None:
                conn = sqlite3.connect(cli / "conversation_summaries.db")
                conn.execute("CREATE TABLE conversation_summaries (conversation_id text, workspace_uris text, last_modified_time datetime)")
                conn.executemany("INSERT INTO conversation_summaries VALUES ('x', ?, ?)", summaries)
                conn.commit()
                conn.close()
            seats.append((sid, tmp / sid))
        return seats

    def test_resume_and_continue_pin_the_conversation_seat(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            seats = self._seats(Path(tmp))
            self.assertEqual(launch.agy_pinned_seat(["--conversation", "c-team"], "/w/a", seats)[0], "agy01")
            self.assertEqual(launch.agy_pinned_seat(["-r", "c-personal"], "/w/a", seats)[0], "personal")
            self.assertEqual(launch.agy_pinned_seat(["-c"], "/w/a", seats)[0], "agy01")  # newest prompt in /w/a
            self.assertEqual(launch.agy_pinned_seat(["--continue"], "/w/b", seats)[0], "personal")
            self.assertEqual(launch.agy_pinned_seat(["-p", "hi"], "/w/a", seats), (None, ""))
            for args, cwd in (
                (["--conversation", "missing"], "/w/a"),
                (["--conversation", "../../etc/passwd"], "/w/a"),
                (["-r"], "/w/a"),
                (["-c"], "/w/none"),
            ):
                with self.assertRaises(LaunchError) as ctx:
                    launch.agy_pinned_seat(args, cwd, seats)
                self.assertEqual(ctx.exception.code, EX_USAGE, args)
                self.assertIn("agu --account", str(ctx.exception))
            with (
                patch.object(launch, "agy_seat_homes", return_value=seats),
                patch.object(launch, "probe_tcp", return_value=True),
            ):
                plan = plan_antigravity(["--conversation", "c-team", "-p", "go on"], {}, dry_run=False)
            self.assertEqual(plan["scheduler_args"], ["run", "--account", "agy01", "--", "--conversation", "c-team", "-p", "go on"])

    def test_seat_homes_from_registry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            reg = Path(tmp) / "reg.json"
            reg.write_text(
                json.dumps(
                    {
                        "profiles": [
                            {"id": "personal", "mode": "default", "home_dir": None},
                            {"id": "agy01", "mode": "isolated", "home_dir": "/seats/agy01"},
                            {"id": "broken", "mode": "isolated"},
                        ]
                    }
                ),
                encoding="utf-8",
            )
            self.assertEqual(launch.agy_seat_homes(reg), [("personal", launch.HOME), ("agy01", Path("/seats/agy01"))])
            self.assertEqual(launch.agy_seat_homes(Path(tmp) / "missing.json"), [])

    def test_dispatcher_replaced_warning(self) -> None:
        from hub.agy_scheduler import agy_dispatcher_replaced

        with tempfile.TemporaryDirectory() as tmp:
            script, elf = Path(tmp) / "agy", Path(tmp) / "agy-elf"
            script.write_text("#!/bin/bash\n", encoding="utf-8")
            elf.write_bytes(b"\x7fELF....")
            self.assertFalse(agy_dispatcher_replaced(script))
            self.assertTrue(agy_dispatcher_replaced(elf))
            self.assertFalse(agy_dispatcher_replaced(Path(tmp) / "missing"))
        with (
            patch("hub.agy_scheduler.agy_dispatcher_replaced", return_value=True),
            patch.object(launch, "probe_tcp", return_value=True),
        ):
            self.assertIn("绕过中枢", plan_antigravity(["-p", "x"], {}, dry_run=True)["notice"])
            self.assertIn("绕过中枢", plan_antigravity(["models"], {}, dry_run=True)["notice"])

    def test_scheduler_route(self) -> None:
        with patch.object(launch, "probe_tcp", return_value=True):
            plan = plan_antigravity(["--model", "x"], {}, dry_run=False)
        self.assertEqual(plan["scheduler_args"], ["run", "--strategy", "session_sticky", "--", "--model", "x"])
        plan = plan_antigravity(["models"], {}, dry_run=False)
        self.assertEqual(plan["argv"], [str(launch.AGY_REAL), "models"])


class CliTests(unittest.TestCase):
    def test_parse_cli(self) -> None:
        self.assertEqual(parse_cli(["--dry-run", "claude"]), ("claude", True, []))
        self.assertEqual(parse_cli(["codex", "--", "--dry-run", "x"]), ("codex", False, ["--dry-run", "x"]))
        for bad in ([], ["gpt"], ["claude", "codex"], ["claude", "-p"]):
            with self.assertRaises(LaunchError):
                parse_cli(bad)

    def test_main_reports_error_code(self) -> None:
        err = io.StringIO()
        with redirect_stderr(err), patch.object(launch, "plan_codex", side_effect=LaunchError(EX_UNAVAILABLE, "down")):
            self.assertEqual(launch.main(["codex"]), EX_UNAVAILABLE)
        self.assertIn("down", err.getvalue())

    def test_main_exec_failure_and_unexpected_errors_return_69(self) -> None:
        plan = {"backend": "B", "config_dir": "/d", "reason": "R", "argv": ["/missing/bin"], "env": {}}
        with (
            redirect_stderr(io.StringIO()),
            patch.object(launch, "plan_codex", return_value=plan),
            patch.object(launch.os, "execvpe", side_effect=FileNotFoundError()),
        ):
            self.assertEqual(launch.main(["codex"]), EX_UNAVAILABLE)
        with redirect_stderr(io.StringIO()), patch.object(launch, "plan_codex", side_effect=RuntimeError("boom")):
            self.assertEqual(launch.main(["codex"]), EX_UNAVAILABLE)
        sched_plan = {"backend": "B", "config_dir": "/d", "reason": "R", "scheduler_args": ["run"]}
        with (
            redirect_stderr(io.StringIO()),
            patch.object(launch, "plan_antigravity", return_value=sched_plan),
            patch("hub.agy_scheduler.main", side_effect=ValueError("bad registry")),
        ):
            self.assertEqual(launch.main(["antigravity"]), EX_UNAVAILABLE)

    def test_main_dry_run_prints_plan(self) -> None:
        out = io.StringIO()
        plan = {"backend": "B", "config_dir": "/d", "reason": "R", "argv": ["x"], "env": {}}
        with redirect_stdout(out), patch.object(launch, "plan_codex", return_value=plan), patch.object(launch.os, "execvpe") as ex:
            self.assertEqual(launch.main(["--dry-run", "codex"]), 0)
        ex.assert_not_called()
        self.assertIn("配置目录：/d", out.getvalue())


if __name__ == "__main__":
    unittest.main()
