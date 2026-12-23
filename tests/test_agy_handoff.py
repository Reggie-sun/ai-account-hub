"""Unit tests for Antigravity CCAM-style auto-switch, Stop hook, handoff brief, and relay loop."""

from __future__ import annotations

from contextlib import redirect_stderr
import http.client
import io
import json
import os
from pathlib import Path
import signal
import sqlite3
import stat
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

from hub import agy_handoff, agy_scheduler
from hub.adapters.antigravity import AntigravityAdapter
from hub.agy_scheduler import AgySchedulerEngine, AgySchedulerServer
from hub.store import HubStore


def _make_summaries_db(
    home_dir: Path,
    *,
    conv_id: str,
    cwd: Path,
    title: str = "Fix payment pipeline",
    preview: str = "Implemented retry logic",
    user_body: str = "Please fix the payment retry pipeline",
    agent_body: str = "Updated retries and verified tests",
    modified: str = "2026-12-22T18:30:00Z",
) -> Path:
    db_dir = home_dir / ".gemini/antigravity-cli"
    db_dir.mkdir(parents=True, exist_ok=True)
    db_path = db_dir / "conversation_summaries.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            """
            CREATE TABLE conversation_summaries (
                conversation_id text PRIMARY KEY,
                title text NOT NULL DEFAULT "",
                preview text NOT NULL DEFAULT "",
                step_count integer NOT NULL DEFAULT 0,
                last_modified_time datetime NOT NULL,
                workspace_uris text NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE VIRTUAL TABLE conversations_fts USING fts5(
                conversation_id UNINDEXED,
                chunk_index UNINDEXED,
                title,
                workspace,
                project,
                user_body,
                agent_body
            )
            """
        )
        conn.execute(
            "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?)",
            (conv_id, title, preview, 8, modified, json.dumps([cwd.resolve().as_uri()])),
        )
        conn.execute(
            "INSERT INTO conversations_fts VALUES (?, ?, ?, ?, ?, ?, ?)",
            (conv_id, 0, title, str(cwd.resolve()), cwd.name, user_body, agent_body),
        )
        conn.commit()
    finally:
        conn.close()
    return db_path


class TestAgyHandoffClassifierAndBrief(unittest.TestCase):
    def test_quota_limit_classifier_positive_and_negative_matrix(self) -> None:
        positives = [
            "Error: RESOURCE_EXHAUSTED: You have exceeded your quota for Gemini 4 Neon",
            "HTTP 429: usage limit reached for your 5-hour window",
            "You've hit your weekly limit. Try again later.",
            "Rate limit exceeded (429): too many requests",
            "API returned quota_exceeded: no remaining quota",
            "Model capacity is exhausted for this tier",
            "当前账号 5 小时额度已耗尽，请稍后再试",
            "\x1b[31mError: out of quota\x1b[0m",
        ]
        for msg in positives:
            with self.subTest(positive=msg):
                self.assertTrue(agy_handoff.is_quota_limit_error(msg))

        negatives = [
            "",
            "   ",
            "USER_CANCELED: cancelled by user",
            "Error: invalid_grant (token expired)",
            "Not signed in. Run `agy login` first.",
            "Error: token_revoked",
            "SyntaxError: unexpected EOF while parsing",
            "dial tcp 127.0.0.1:443: connection refused",
            "Exit code 1: unit test failed in test_auth.py",
        ]
        for msg in negatives:
            with self.subTest(negative=msg):
                self.assertFalse(agy_handoff.is_quota_limit_error(msg))

    def test_build_handoff_brief_combines_transcript_db_artifacts_and_redacts_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            seat_home = root / "seat-a"
            state_dir = root / "state"
            work_dir = root / "workspace"
            work_dir.mkdir()
            conv_id = "11111111-2222-3333-4444-555555555555"

            _make_summaries_db(seat_home, conv_id=conv_id, cwd=work_dir)
            brain_dir = seat_home / ".gemini/antigravity-cli/brain" / conv_id
            logs_dir = brain_dir / ".system_generated/logs"
            logs_dir.mkdir(parents=True)
            (brain_dir / "implementation_plan.md").write_text("# Plan\nStep 1 done\n", encoding="utf-8")

            transcript = logs_dir / "transcript.jsonl"
            transcript.write_text(
                "\n".join(
                    [
                        json.dumps(
                            {
                                "type": "USER_INPUT",
                                "content": "<USER_REQUEST>\nRefactor billing module; contact secret.person@example.com with Bearer ya29.supersecretvalue123456\n</USER_REQUEST>\n<ADDITIONAL_METADATA>noise</ADDITIONAL_METADATA>",
                            }
                        ),
                        json.dumps(
                            {
                                "type": "PLANNER_RESPONSE",
                                "model": "gemini-4-neon-high",
                                "content": "Finished updating billing.py, running tests next.",
                                "tool_calls": [
                                    {"name": "edit_file", "args": {"Path": str(work_dir / "billing.py")}},
                                    {"name": "write_file", "args": {"Path": str(work_dir / "test_billing.py")}},
                                ],
                            }
                        ),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )

            # Seed an expired brief file to verify 7-day pruning.
            state_dir.mkdir(parents=True)
            stale = state_dir / "handoff-old.md"
            stale.write_text("stale", encoding="utf-8")
            old_ts = time.time() - (8 * 86400)
            os.utime(stale, (old_ts, old_ts))

            brief = agy_handoff.build_handoff_brief(
                cwd=str(work_dir),
                source_seat_id="agy07",
                source_seat_name="agy07",
                source_home=seat_home,
                conversation_id=conv_id,
                transcript_path=transcript,
                artifact_dir=brain_dir,
                last_user_input="Please finish running unit tests",
                error="RESOURCE_EXHAUSTED for secret.person@example.com",
                state_dir=state_dir,
            )

            self.assertTrue(brief.is_file())
            self.assertFalse(stale.exists())
            mode = stat.S_IMODE(brief.stat().st_mode)
            self.assertEqual(mode, 0o600)

            content = brief.read_text(encoding="utf-8")
            self.assertLessEqual(len(content), agy_handoff.MAX_BRIEF_CHARS)
            self.assertIn("Fix payment pipeline", content)
            self.assertIn("Finished updating billing.py", content)
            self.assertIn("Please finish running unit tests", content)
            self.assertIn("billing.py", content)
            self.assertIn("implementation_plan.md", content)
            # Zero PII / token leakage and stripped XML metadata wrapper
            self.assertNotIn("secret.person@example.com", content)
            self.assertNotIn("ya29.supersecretvalue123456", content)
            self.assertNotIn("<ADDITIONAL_METADATA>", content)
            self.assertIn("<redacted>", content)

    def test_ensure_seat_hooks_preserves_existing_hooks_non_destructively(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            seat_home = Path(tmp) / "seat"
            hooks_file = seat_home / ".gemini/config/hooks.json"
            hooks_file.parent.mkdir(parents=True)
            original = {
                "project-memory": {
                    "SessionStart": [{"type": "command", "command": "/bin/pm start", "timeout": 3}],
                    "Stop": [{"type": "command", "command": "/bin/pm stop", "timeout": 3}],
                },
                "five-plus-one": {
                    "Stop": [{"type": "command", "command": "/bin/5p1 stop", "timeout": 3}],
                },
            }
            hooks_file.write_text(json.dumps(original, indent=2), encoding="utf-8")

            updated_path = agy_handoff.ensure_seat_hooks(seat_home, hook_cmd="/usr/local/bin/agu-hook")
            self.assertEqual(updated_path, hooks_file)
            merged = json.loads(hooks_file.read_text(encoding="utf-8"))
            self.assertEqual(merged["project-memory"], original["project-memory"])
            self.assertEqual(merged["five-plus-one"], original["five-plus-one"])
            self.assertEqual(
                merged[agy_handoff.HOOK_KEY],
                {"Stop": [{"type": "command", "command": "/usr/local/bin/agu-hook", "timeout": 10}]},
            )
            self.assertEqual(stat.S_IMODE(hooks_file.stat().st_mode), 0o600)

    def test_rewrite_args_for_handoff_preserves_model_and_strips_old_resume_or_prompt(self) -> None:
        interactive = agy_handoff.rewrite_args_for_handoff(
            ["--model", "gemini-4-neon-high", "--effort=high", "-r", "old-conv-id", "-c", "-i", "old prompt"],
            "continue from brief",
            is_print_mode=False,
        )
        self.assertEqual(
            interactive,
            ["--model", "gemini-4-neon-high", "--effort=high", "-i", "continue from brief"],
        )

        printed = agy_handoff.rewrite_args_for_handoff(
            ["--model", "gemini-4-neon-high", "--output-format", "json", "-p", "initial task"],
            "continue from brief",
            is_print_mode=True,
        )
        self.assertEqual(
            printed,
            ["--model", "gemini-4-neon-high", "--output-format", "json", "-p", "continue from brief"],
        )


class TestAgyStopHookAndRelay(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.store = HubStore(self.root / "hub")
        self.adapter = AntigravityAdapter(self.store)
        self.seat_a_home = self.root / "seat-a"
        self.seat_b_home = self.root / "seat-b"
        self.seat_a_home.mkdir()
        self.seat_b_home.mkdir()
        self.adapter._save_registry(
            {
                "current_id": "agy07",
                "strategy": "session_sticky",
                "profiles": [
                    {
                        "id": "agy07",
                        "slot": 7,
                        "name": "agy07",
                        "email": "a@example.com",
                        "plan": "Google Personal",
                        "mode": "isolated",
                        "home_dir": str(self.seat_a_home),
                        "builtin": False,
                        "enabled": True,
                        "in_scheduler": True,
                    },
                    {
                        "id": "personal",
                        "slot": 1,
                        "name": "个人主账号",
                        "email": "b@example.com",
                        "plan": "Google Personal",
                        "mode": "isolated",
                        "home_dir": str(self.seat_b_home),
                        "builtin": True,
                        "enabled": True,
                        "in_scheduler": True,
                    },
                ],
            }
        )
        self.engine = AgySchedulerEngine(self.store)
        self.engine.sync_accounts(
            [
                {
                    "id": "agy07",
                    "name": "agy07",
                    "email": "a@example.com",
                    "plan": "Google Personal",
                    "status": "available",
                    "weekly": {"remaining_percent": 99.0, "known": True},
                    "five_hour": {"remaining_percent": 99.0, "known": True},
                    "scoped_windows": [],
                    "meta": {"mode": "isolated", "models_desc": "Gemini 4 Neon, Gemini 4 Hydrogen"},
                },
                {
                    "id": "personal",
                    "name": "个人主账号",
                    "email": "b@example.com",
                    "plan": "Google Personal",
                    "status": "available",
                    "weekly": {"remaining_percent": 40.0, "known": True},
                    "five_hour": {"remaining_percent": 80.0, "known": True},
                    "scoped_windows": [],
                    "meta": {"mode": "isolated", "models_desc": "Gemini 4 Neon, Gemini 4 Hydrogen"},
                },
            ]
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_mark_limited_and_exclude_ids_immediately_route_to_healthy_sibling(self) -> None:
        first = self.engine.pick_seat()
        self.assertTrue(first["ok"])
        self.assertEqual(first["account"]["id"], "agy07")

        # exclude_ids skips agy07 even before cooldown
        second = self.engine.pick_seat(exclude_ids=["agy07"])
        self.assertTrue(second["ok"])
        self.assertEqual(second["account"]["id"], "personal")

        # mark_limited immediately puts agy07 in cooldown without waiting for cache TTL
        ml = self.engine.mark_limited("agy07", cooldown_sec=600, reason="RESOURCE_EXHAUSTED")
        self.assertTrue(ml["ok"])
        after = self.engine.pick_seat()
        self.assertTrue(after["ok"])
        self.assertEqual(after["account"]["id"], "personal")

        # HTTP endpoint /api/mark-limited + /api/pick(exclude_ids)
        srv = AgySchedulerServer(self.engine, host="127.0.0.1", port=0)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
            conn.request(
                "POST",
                "/api/mark-limited",
                body=json.dumps({"account_id": "personal", "cooldown_sec": 300, "reason": "quota"}),
                headers={"Host": f"127.0.0.1:{port}", "Content-Type": "application/json"},
            )
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            resp.read()
            conn.close()

            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
            conn.request(
                "POST",
                "/api/pick",
                body=json.dumps({"exclude_ids": ["agy07", "personal"]}),
                headers={"Host": f"127.0.0.1:{port}", "Content-Type": "application/json"},
            )
            resp = conn.getresponse()
            self.assertEqual(resp.status, 409)
            resp.read()
            conn.close()
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(timeout=2)

    def test_stop_hook_marks_limited_writes_handoff_and_signals_agy_pid(self) -> None:
        handoff_file = self.root / "pending-handoff.json"
        posted: list[tuple[str, dict]] = []
        killed: list[tuple[int, int]] = []

        def fake_post(_port: int, path: str, body: dict):
            posted.append((path, body))
            if path == "/api/mark-limited":
                return 200, {"ok": True}
            if path == "/api/pick":
                return 200, {"ok": True, "account": {"id": "personal", "name": "个人主账号"}}
            return 404, {}

        event = {
            "conversationId": "conv-abc-123",
            "terminationReason": "ERROR",
            "error": "RESOURCE_EXHAUSTED: weekly quota exceeded",
            "transcriptPath": str(self.root / "t.jsonl"),
            "artifactDirectoryPath": str(self.root / "brain"),
            "modelName": "gemini-4-neon-high",
            "lastUserInput": "Finish the migration",
            "cwd": str(self.root),
        }
        env = {
            "AI_HUB_AGY_RELAY": "1",
            "AI_HUB_AGY_SEAT_ID": "agy07",
            "AI_HUB_AGY_SEAT_NAME": "agy07",
            "AI_HUB_AGY_SEAT_HOME": str(self.seat_a_home),
            "AI_HUB_AGY_HANDOFF_FILE": str(handoff_file),
            "AI_HUB_AGY_SCHED_PORT": "4319",
            "AI_HUB_AGY_SUPERVISOR_PID": "99999",
        }
        res = agy_handoff.run_stop_hook(
            json.dumps(event),
            env=env,
            post_fn=fake_post,
            kill_fn=lambda pid, sig: killed.append((pid, sig)),
            find_pid_fn=lambda supervisor_pid=None: 42424,
        )
        self.assertEqual(res["action"], "handoff")
        self.assertEqual(res["target_seat_id"], "personal")
        self.assertEqual(res["signaled_pid"], 42424)
        self.assertEqual(killed, [(42424, signal.SIGTERM)])
        self.assertEqual([p for p, _ in posted], ["/api/mark-limited", "/api/pick"])
        self.assertEqual(posted[1][1]["exclude_ids"], ["agy07"])
        self.assertTrue(handoff_file.is_file())
        written = json.loads(handoff_file.read_text(encoding="utf-8"))
        self.assertEqual(written["conversation_id"], "conv-abc-123")
        self.assertEqual(written["last_user_input"], "Finish the migration")

        # Guard 1: second call on same handoff file is a no-op
        res2 = agy_handoff.run_stop_hook(
            json.dumps(event),
            env=env,
            post_fn=fake_post,
            kill_fn=lambda pid, sig: killed.append((pid, sig)),
            find_pid_fn=lambda supervisor_pid=None: 42424,
        )
        self.assertEqual(res2["reason"], "already_triggered")

        # Guard 2: no-op when not in relay mode
        res3 = agy_handoff.run_stop_hook(json.dumps(event), env={}, post_fn=fake_post)
        self.assertEqual(res3["reason"], "not_relayed")

        # Guard 3: never kills agy when no replacement seat is available
        handoff_file.unlink()
        killed.clear()
        res4 = agy_handoff.run_stop_hook(
            json.dumps(event),
            env=env,
            post_fn=lambda _p, path, _b: (200, {"ok": True}) if path == "/api/mark-limited" else (409, {"ok": False}),
            kill_fn=lambda pid, sig: killed.append((pid, sig)),
            find_pid_fn=lambda supervisor_pid=None: 42424,
        )
        self.assertEqual(res4["action"], "no_replacement")
        self.assertEqual(killed, [])
        self.assertFalse(handoff_file.exists())

    def test_interactive_relay_loop_switches_seat_with_handoff_brief(self) -> None:
        work_dir = self.root / "repo"
        work_dir.mkdir()
        _make_summaries_db(self.seat_a_home, conv_id="conv-relay-1", cwd=work_dir)
        state_dir = self.root / "handoff-state"
        launched: list[tuple[list[str], dict[str, str]]] = []

        def fake_http(method: str, path: str, body=None, **_kw):
            if method == "GET" and path == "/api/status":
                return 200, self.engine.status()
            if method == "POST" and path == "/api/lease":
                res = self.engine.lease(
                    strategy=(body or {}).get("strategy"),
                    model=(body or {}).get("model"),
                    account_id=(body or {}).get("account_id"),
                    exclude_ids=(body or {}).get("exclude_ids"),
                )
                return (200 if res.get("ok") else 409), res
            if method == "POST" and path == "/api/pick":
                res = self.engine.pick_seat(
                    strategy=(body or {}).get("strategy"),
                    model=(body or {}).get("model"),
                    exclude_ids=(body or {}).get("exclude_ids"),
                )
                return (200 if res.get("ok") else 409), res
            if method == "POST" and path == "/api/release":
                return 200, self.engine.release(
                    str((body or {}).get("lease_id") or ""),
                    rate_limited=bool((body or {}).get("rate_limited")),
                )
            if method == "POST" and path == "/api/mark-limited":
                return 200, self.engine.mark_limited(str((body or {}).get("account_id") or ""))
            return 404, {}

        def fake_popen(cmd: list[str], **kwargs):
            env = kwargs.get("env") or {}
            launched.append((list(cmd), dict(env)))
            proc = MagicMock()
            if len(launched) == 1:
                # Simulate Stop hook writing handoff payload before terminating Seat A
                hf = Path(env["AI_HUB_AGY_HANDOFF_FILE"])
                hf.parent.mkdir(parents=True, exist_ok=True)
                hf.write_text(
                    json.dumps(
                        {
                            "source_seat_id": "agy07",
                            "source_seat_name": "agy07",
                            "source_home": str(self.seat_a_home),
                            "conversation_id": "conv-relay-1",
                            "last_user_input": "Deploy the fix",
                            "model": "gemini-4-neon-high",
                            "cwd": str(work_dir),
                            "error": "RESOURCE_EXHAUSTED",
                        }
                    ),
                    encoding="utf-8",
                )
                proc.wait.return_value = -15
            else:
                proc.wait.return_value = 0
            return proc

        err = io.StringIO()
        with (
            patch.dict(os.environ, {"AI_HUB_AGY_HANDOFF_DIR": str(state_dir)}),
            patch.object(agy_handoff, "_git_status_snapshot", return_value="## main\n M app.py"),
            patch.object(agy_scheduler, "_http_json", side_effect=fake_http),
            patch.object(agy_scheduler.subprocess, "Popen", side_effect=fake_popen),
            patch("os.getcwd", return_value=str(work_dir)),
            redirect_stderr(err),
        ):
            rc = agy_scheduler.main(["run", "--", "--model", "gemini-4-neon-high", "-r", "old-id"])

        self.assertEqual(rc, 0)
        self.assertEqual(len(launched), 2)
        # First hop ran on agy07
        self.assertEqual(launched[0][0][1], str(self.seat_a_home))
        # Second hop switched to personal, preserved --model, stripped -r, added -i <continuation>
        cmd2 = launched[1][0]
        self.assertEqual(cmd2[1], str(self.seat_b_home))
        self.assertIn("--model", cmd2)
        self.assertIn("gemini-4-neon-high", cmd2)
        self.assertNotIn("-r", cmd2)
        self.assertIn("-i", cmd2)
        prompt_val = cmd2[cmd2.index("-i") + 1]
        self.assertIn("handoff", prompt_val.lower())
        self.assertIn("Deploy the fix", prompt_val)
        self.assertIn("已生成交接记忆", err.getvalue())
        # Verify agy07 was cooled down immediately
        self.assertGreater(self.engine.status()["per_account"]["agy07"]["cooldown_remaining"], 0.0)

    def test_print_mode_quota_stderr_retries_automatically_on_next_seat(self) -> None:
        state_dir = self.root / "handoff-state-p"
        launched: list[list[str]] = []

        def fake_http(method: str, path: str, body=None, **_kw):
            if method == "GET" and path == "/api/status":
                return 200, self.engine.status()
            if method == "POST" and path == "/api/lease":
                res = self.engine.lease(exclude_ids=(body or {}).get("exclude_ids"))
                return (200 if res.get("ok") else 409), res
            if method == "POST" and path == "/api/pick":
                res = self.engine.pick_seat(exclude_ids=(body or {}).get("exclude_ids"))
                return (200 if res.get("ok") else 409), res
            if method == "POST" and path == "/api/release":
                return 200, self.engine.release(
                    str((body or {}).get("lease_id") or ""),
                    rate_limited=bool((body or {}).get("rate_limited")),
                )
            if method == "POST" and path == "/api/mark-limited":
                return 200, self.engine.mark_limited(str((body or {}).get("account_id") or ""))
            return 404, {}

        def fake_popen(cmd: list[str], **_kwargs):
            launched.append(list(cmd))
            proc = MagicMock()
            if len(launched) == 1:
                proc.stderr = io.BytesIO(b"Error: RESOURCE_EXHAUSTED: usage limit reached\n")
                proc.wait.return_value = 1
            else:
                proc.stderr = io.BytesIO(b"")
                proc.wait.return_value = 0
            return proc

        err = io.StringIO()
        with (
            patch.dict(os.environ, {"AI_HUB_AGY_HANDOFF_DIR": str(state_dir)}),
            patch.object(agy_scheduler, "_http_json", side_effect=fake_http),
            patch.object(agy_scheduler.subprocess, "Popen", side_effect=fake_popen),
            redirect_stderr(err),
        ):
            rc = agy_scheduler.main(["run", "--", "-p", "summarize repo"])

        self.assertEqual(rc, 0)
        self.assertEqual(len(launched), 2)
        self.assertEqual(launched[0][1], str(self.seat_a_home))
        self.assertEqual(launched[1][1], str(self.seat_b_home))
        self.assertEqual(launched[1][2:], ["-p", "summarize repo"])
        self.assertIn("自动重试", err.getvalue())

    def test_agu_next_dry_run_builds_brief_and_selects_other_seat(self) -> None:
        work_dir = self.root / "proj"
        work_dir.mkdir()
        _make_summaries_db(self.seat_a_home, conv_id="conv-next-1", cwd=work_dir, title="Build auth UI")
        state_dir = self.root / "state-next"

        def fake_http(method: str, path: str, body=None, **_kw):
            if method == "GET" and path == "/api/status":
                return 200, self.engine.status()
            if method == "POST" and path == "/api/pick":
                res = self.engine.pick_seat(
                    strategy=(body or {}).get("strategy"),
                    account_id=(body or {}).get("account_id"),
                    exclude_ids=(body or {}).get("exclude_ids"),
                )
                return (200 if res.get("ok") else 409), res
            return 404, {}

        err = io.StringIO()
        with (
            patch.dict(os.environ, {"AI_HUB_AGY_HANDOFF_DIR": str(state_dir)}),
            patch.object(agy_scheduler, "_registered_seats", return_value=[("agy07", "agy07", self.seat_a_home), ("personal", "个人主账号", self.seat_b_home)]),
            patch.object(agy_scheduler, "_http_json", side_effect=fake_http),
            patch("os.getcwd", return_value=str(work_dir)),
            redirect_stderr(err),
        ):
            rc = agy_scheduler.main(["next", "--dry-run"])

        self.assertEqual(rc, 0)
        self.assertIn("目标席位: 个人主账号", err.getvalue())
        briefs = list(state_dir.glob("handoff-*.md"))
        self.assertEqual(len(briefs), 1)
        self.assertIn("Build auth UI", briefs[0].read_text(encoding="utf-8"))

    def test_pinned_account_without_auto_switch_disables_relay_env(self) -> None:
        captured_envs: list[dict[str, str]] = []

        def fake_http(method: str, path: str, body=None, **_kw):
            if method == "GET" and path == "/api/status":
                return 200, self.engine.status()
            if method == "POST" and path == "/api/lease":
                res = self.engine.lease(account_id=(body or {}).get("account_id"))
                return (200 if res.get("ok") else 409), res
            if method == "POST" and path == "/api/release":
                return 200, self.engine.release(str((body or {}).get("lease_id") or ""))
            return 404, {}

        def fake_popen(_cmd: list[str], **kwargs):
            captured_envs.append(dict(kwargs.get("env") or {}))
            proc = MagicMock()
            proc.wait.return_value = 0
            return proc

        with (
            patch.object(agy_scheduler, "_http_json", side_effect=fake_http),
            patch.object(agy_scheduler.subprocess, "Popen", side_effect=fake_popen),
            redirect_stderr(io.StringIO()),
        ):
            rc = agy_scheduler.main(["run", "--account", "agy07", "--", "-p", "hi"])
        self.assertEqual(rc, 0)
        self.assertEqual(len(captured_envs), 1)
        self.assertNotIn("AI_HUB_AGY_RELAY", captured_envs[0])

    def test_desktop_app_handoff_dry_run_builds_brief_and_excludes_source_seat(self) -> None:
        work_dir = self.root / "app-proj"
        work_dir.mkdir()
        _make_summaries_db(self.seat_a_home, conv_id="conv-app-1", cwd=work_dir, title="Desktop task")
        state_dir = self.root / "state-app"

        def fake_http(method: str, path: str, body=None, **_kw):
            if method == "GET" and path == "/api/status":
                return 200, self.engine.status()
            if method == "POST" and path == "/api/pick":
                res = self.engine.pick_seat(
                    strategy=(body or {}).get("strategy"),
                    account_id=(body or {}).get("account_id"),
                    exclude_ids=(body or {}).get("exclude_ids"),
                )
                return (200 if res.get("ok") else 409), res
            return 404, {}

        err = io.StringIO()
        with (
            patch.dict(os.environ, {"AI_HUB_AGY_HANDOFF_DIR": str(state_dir)}),
            patch.object(agy_scheduler, "_registered_seats", return_value=[("agy07", "agy07", self.seat_a_home), ("personal", "个人主账号", self.seat_b_home)]),
            patch.object(agy_scheduler, "_http_json", side_effect=fake_http),
            patch("os.getcwd", return_value=str(work_dir)),
            redirect_stderr(err),
        ):
            rc = agy_scheduler.main(["app", "--handoff", "--dry-run"])

        self.assertEqual(rc, 0)
        self.assertIn("个人主账号", err.getvalue())
        self.assertIn("已生成交接记忆文件", err.getvalue())
        self.assertEqual(len(list(state_dir.glob("handoff-*.md"))), 1)


if __name__ == "__main__":
    unittest.main()
