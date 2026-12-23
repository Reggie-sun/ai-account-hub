"""CCAM-style auto-switch, Stop hook, and zero-token handoff brief builder for Antigravity (`agu` / `agy`).

Design goals:
- Strictly local, zero model tokens consumed when building handoff memory.
- Never reads, copies, or logs OAuth credentials, tokens, or raw emails.
- Non-destructively merges our `Stop` hook into each seat's `$HOME/.gemini/config/hooks.json`,
  preserving existing hooks (`project-memory`, `five-plus-one`, user hooks).
- Activates ONLY inside hub-relayed sessions (`AI_HUB_AGY_RELAY=1`), never interfering with
  unrelated Antigravity Desktop App or pinned manual runs.
"""

from __future__ import annotations

from datetime import datetime, timezone
import http.client
import json
import os
from pathlib import Path
import re
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
from typing import Any, Mapping
from urllib.parse import unquote, urlparse

from .models import mask_email, sanitize_text

HOOK_KEY = "ai-account-hub-auto-switch"
DEFAULT_STATE_DIR = Path.home() / ".local/state/ai-account-hub/agy-handoff"
DEFAULT_HOOK_BIN = Path.home() / ".local/bin/agu-hook"
AGY_REGISTRY_PATH = Path.home() / ".local/share/ai-account-hub/antigravity_profiles.json"
MAX_BRIEF_CHARS = 16000
BRIEF_TTL_SECONDS = 7 * 86400
DEFAULT_COOLDOWN_SECONDS = 900.0

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_USER_REQ_RE = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.DOTALL)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_SECRET_RE = re.compile(
    r"(?:Bearer\s+[A-Za-z0-9._~+/=-]{12,}|ya29\.[A-Za-z0-9._-]{16,}|sk-[A-Za-z0-9_-]{16,}|"
    r"(?:access_token|refresh_token|api_key|token)=[^\s&\"']+)",
    re.IGNORECASE,
)

_AUTH_OR_CANCEL_RE = re.compile(
    r"\b(?:invalid_grant|not signed in|not logged in|signed out|unauthenticated|"
    r"token_revoked|user_canceled|cancelled by user|canceled by user)\b",
    re.IGNORECASE,
)

_QUOTA_LIMIT_RE = re.compile(
    r"(?:"
    r"\bresource[_ ]exhausted\b|"
    r"\bquota[_ ]exceeded\b|"
    r"\bout of quota\b|"
    r"\binsufficient[_ ]quota\b|"
    r"\bno remaining quota\b|"
    r"\bquota\b.{0,32}\b(?:exhausted|exceeded|depleted|reached|limit)\b|"
    r"\busage limit\b|"
    r"\b(?:hit|reached|exceeded)\s+(?:your\s+)?(?:\d+[- ]?hour\s+|weekly\s+|daily\s+|model\s+|usage\s+)?limit\b|"
    r"\brate[_ ]limit[_ ]exceeded\b|"
    r"\btoo many requests\b|"
    r"\bcapacity\s+(?:is\s+)?exhausted\b|"
    r"\b429\b.{0,48}\b(?:quota|limit|exhausted|rate)\b|"
    r"(?:quota|limit|exhausted|rate).{0,48}\b429\b|"
    r"额度.{0,12}(?:耗尽|用完|不足|上限)|"
    r"达到.{0,12}(?:额度|使用|频率)上限"
    r")",
    re.IGNORECASE,
)

_TOUCH_TOOL_NAMES = frozenset(
    {
        "edit_file",
        "write_file",
        "write_to_file",
        "replace_file_content",
        "multi_replace_file_content",
        "create_file",
        "delete_file",
    }
)
_PATH_ARG_KEYS = ("Path", "path", "TargetFile", "target_file", "file_path", "AbsolutePath", "absolute_path")

# Flags accepted by `agy.real` (Go flag style: -name and --name are equivalent).
_STRIP_VALUE_FLAGS = frozenset({"r", "resume", "conversation", "i", "prompt-interactive"})
_STRIP_BOOL_FLAGS = frozenset({"c", "continue"})
_PRINT_VALUE_FLAGS = frozenset({"p", "print", "prompt"})
_KEEP_VALUE_FLAGS = frozenset(
    {
        "add-dir",
        "agent",
        "effort",
        "hub-port",
        "input-format",
        "json-schema",
        "log-file",
        "mode",
        "model",
        "output-format",
        "print-timeout",
        "project",
        "settings",
    }
)


def handoff_state_dir(override: Path | None = None) -> Path:
    if override is not None:
        return Path(override)
    env_dir = os.environ.get("AI_HUB_AGY_HANDOFF_DIR")
    if env_dir:
        return Path(env_dir)
    return DEFAULT_STATE_DIR


def is_quota_limit_error(text: str | None) -> bool:
    """Return True only for genuine quota / usage-limit exhaustion errors."""
    if not text:
        return False
    cleaned = _ANSI_RE.sub("", str(text)).strip()
    if not cleaned:
        return False
    if _AUTH_OR_CANCEL_RE.search(cleaned):
        return False
    return bool(_QUOTA_LIMIT_RE.search(cleaned))


def _redact_sensitive(text: str) -> str:
    if not text:
        return ""
    cleaned = _ANSI_RE.sub("", text).replace("\r", "")
    cleaned = _SECRET_RE.sub("<redacted>", cleaned)
    cleaned = _EMAIL_RE.sub(lambda m: mask_email(m.group(0)), cleaned)
    return cleaned


def _clip(text: str, limit: int) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"


def _atomic_write_text(path: Path, content: str, *, mode: int = 0o600) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.chmod(tmp_name, mode)
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise
    return path


def prune_stale_handoffs(state_dir: Path, *, max_age_sec: float = BRIEF_TTL_SECONDS) -> None:
    if not state_dir.is_dir():
        return
    cutoff = time.time() - max_age_sec
    for child in state_dir.iterdir():
        if child.suffix not in (".md", ".json"):
            continue
        try:
            if child.is_file() and child.stat().st_mtime < cutoff:
                child.unlink(missing_ok=True)
        except OSError:
            continue


def _candidate_transcript_paths(
    transcript_path: str | Path | None,
    source_home: Path | None,
    conversation_id: str | None,
) -> list[Path]:
    out: list[Path] = []
    if transcript_path:
        out.append(Path(transcript_path))
    if source_home and conversation_id and all(ch.isalnum() or ch == "-" for ch in conversation_id):
        for subdir in ("antigravity-cli", "antigravity"):
            out.append(source_home / ".gemini" / subdir / "brain" / conversation_id / ".system_generated/logs/transcript.jsonl")
    return out


def _extract_from_transcript(path: Path) -> dict[str, Any]:
    user_messages: list[str] = []
    last_assistant = ""
    touched_files: list[str] = []
    seen_files: set[str] = set()
    model_name = ""

    try:
        raw_lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return {}

    for line in raw_lines:
        stripped = line.strip()
        if not stripped:
            continue
        try:
            rec = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if not isinstance(rec, dict):
            continue
        rec_type = str(rec.get("type") or "")
        if rec_type == "USER_INPUT":
            content = str(rec.get("content") or "").strip()
            m_req = _USER_REQ_RE.search(content)
            if m_req:
                content = m_req.group(1).strip()
            if content:
                user_messages.append(content)
        elif rec_type == "PLANNER_RESPONSE":
            if rec.get("model"):
                model_name = str(rec["model"])
            content = str(rec.get("content") or "").strip()
            if content:
                last_assistant = content
            for tc in rec.get("tool_calls") or []:
                if not isinstance(tc, dict):
                    continue
                tname = str(tc.get("name") or "")
                args = tc.get("args") if isinstance(tc.get("args"), dict) else tc.get("arguments")
                if not isinstance(args, dict):
                    continue
                if tname in _TOUCH_TOOL_NAMES or any(k in args for k in ("TargetFile", "Path")):
                    for key in _PATH_ARG_KEYS:
                        val = args.get(key)
                        if isinstance(val, str) and val.strip() and val not in seen_files:
                            if tname in _TOUCH_TOOL_NAMES:
                                seen_files.add(val)
                                touched_files.append(val)
                                break

    return {
        "user_messages": user_messages,
        "last_assistant": last_assistant,
        "touched_files": touched_files,
        "model": model_name,
    }


def _extract_from_summaries_db(
    source_home: Path | None,
    conversation_id: str | None,
    cwd: str | None,
) -> dict[str, Any]:
    if not source_home:
        return {}
    for subdir in ("antigravity-cli", "antigravity"):
        db_path = source_home / ".gemini" / subdir / "conversation_summaries.db"
        if not db_path.is_file():
            continue
        try:
            conn = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True, timeout=1.0)
        except sqlite3.Error:
            continue
        try:
            cid = conversation_id
            title = ""
            preview = ""
            if cid:
                row = conn.execute(
                    "SELECT conversation_id, title, preview FROM conversation_summaries WHERE conversation_id = ?",
                    (cid,),
                ).fetchone()
                if row:
                    cid, title, preview = str(row[0]), str(row[1] or ""), str(row[2] or "")
            elif cwd:
                target = os.path.realpath(cwd)
                rows = conn.execute(
                    "SELECT conversation_id, title, preview, workspace_uris, last_modified_time "
                    "FROM conversation_summaries ORDER BY last_modified_time DESC LIMIT 50"
                ).fetchall()
                for r_cid, r_title, r_preview, uris, _mod in rows:
                    try:
                        ws_list = json.loads(uris)
                    except (TypeError, ValueError):
                        continue
                    if any(
                        isinstance(u, str) and u.startswith("file://") and os.path.realpath(unquote(urlparse(u).path)) == target
                        for u in (ws_list if isinstance(ws_list, list) else [])
                    ):
                        cid, title, preview = str(r_cid), str(r_title or ""), str(r_preview or "")
                        break
            if not cid:
                continue
            user_chunks: list[str] = []
            agent_chunks: list[str] = []
            try:
                fts_rows = conn.execute(
                    "SELECT title, user_body, agent_body FROM conversations_fts "
                    "WHERE conversation_id = ? ORDER BY chunk_index ASC",
                    (cid,),
                ).fetchall()
                for f_title, u_body, a_body in fts_rows:
                    if not title and f_title:
                        title = str(f_title)
                    if u_body and str(u_body).strip():
                        user_chunks.append(str(u_body).strip())
                    if a_body and str(a_body).strip():
                        agent_chunks.append(str(a_body).strip())
            except sqlite3.Error:
                pass
            return {
                "conversation_id": cid,
                "title": title,
                "preview": preview,
                "user_body": "\n\n".join(user_chunks),
                "agent_body": "\n\n".join(agent_chunks),
            }
        except sqlite3.Error:
            continue
        finally:
            conn.close()
    return {}


def _list_artifacts(
    artifact_dir: str | Path | None,
    source_home: Path | None,
    conversation_id: str | None,
) -> list[Path]:
    candidates: list[Path] = []
    if artifact_dir:
        candidates.append(Path(artifact_dir))
    if source_home and conversation_id and all(ch.isalnum() or ch == "-" for ch in conversation_id):
        for subdir in ("antigravity-cli", "antigravity"):
            candidates.append(source_home / ".gemini" / subdir / "brain" / conversation_id)
    seen: set[Path] = set()
    found: list[Path] = []
    for base in candidates:
        if not base.is_dir():
            continue
        try:
            for item in sorted(base.glob("*.md")):
                if item.is_file() and item not in seen:
                    seen.add(item)
                    found.append(item)
        except OSError:
            continue
        if found:
            break
    return found[:8]


def _git_status_snapshot(cwd: str | None) -> str:
    if not cwd or not Path(cwd).is_dir():
        return ""
    try:
        res = subprocess.run(
            ["git", "status", "--short", "--branch"],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    if res.returncode != 0:
        return ""
    return _clip(res.stdout.strip(), 800)


def build_handoff_brief(
    *,
    cwd: str,
    source_seat_id: str,
    source_seat_name: str = "",
    source_home: Path | None = None,
    conversation_id: str | None = None,
    transcript_path: str | Path | None = None,
    artifact_dir: str | Path | None = None,
    last_user_input: str | None = None,
    model: str | None = None,
    error: str | None = None,
    reason: str = "quota_limit",
    state_dir: Path | None = None,
) -> Path:
    """Build a private (0600), zero-token structured Markdown handoff brief for the next seat."""
    out_dir = handoff_state_dir(state_dir)
    out_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    prune_stale_handoffs(out_dir)

    transcript_data: dict[str, Any] = {}
    used_transcript: Path | None = None
    for cand in _candidate_transcript_paths(transcript_path, source_home, conversation_id):
        if cand.is_file():
            transcript_data = _extract_from_transcript(cand)
            if transcript_data:
                used_transcript = cand
                break

    db_data = _extract_from_summaries_db(source_home, conversation_id, cwd)
    eff_conv_id = conversation_id or db_data.get("conversation_id") or ""
    if not used_transcript and eff_conv_id:
        for cand in _candidate_transcript_paths(None, source_home, eff_conv_id):
            if cand.is_file():
                transcript_data = _extract_from_transcript(cand)
                if transcript_data:
                    used_transcript = cand
                    break

    artifacts = _list_artifacts(artifact_dir, source_home, eff_conv_id or None)
    git_snap = _git_status_snapshot(cwd)

    title = _redact_sensitive(str(db_data.get("title") or "")).strip() or f"Antigravity Session ({Path(cwd).name})"
    user_msgs: list[str] = transcript_data.get("user_messages") or []
    last_assistant = str(transcript_data.get("last_assistant") or "")
    touched_files: list[str] = transcript_data.get("touched_files") or []
    eff_model = model or str(transcript_data.get("model") or "")

    if not user_msgs and db_data.get("user_body"):
        user_msgs = [str(db_data["user_body"])]
    if not last_assistant and db_data.get("agent_body"):
        last_assistant = str(db_data["agent_body"])[-3500:]
    elif not last_assistant and db_data.get("preview"):
        last_assistant = str(db_data["preview"])

    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    seat_label = sanitize_text(source_seat_name or source_seat_id, 60)

    sections: list[str] = [
        f"# Antigravity Handoff Brief: {title}",
        "",
        "## Session Metadata",
        f"- **Working Directory**: `{cwd}`",
        f"- **Previous Seat**: `{seat_label}` (`{source_seat_id}`)",
        f"- **Handoff Reason**: `{reason}`",
        f"- **Timestamp**: {now_str}",
    ]
    if eff_conv_id:
        sections.append(f"- **Previous Conversation ID**: `{eff_conv_id}`")
    if eff_model:
        sections.append(f"- **Model**: `{eff_model}`")
    if used_transcript:
        sections.append(f"- **Source Transcript**: `{used_transcript}`")
    if error:
        sections.append(f"- **Trigger Error**: `{_clip(_redact_sensitive(error), 260)}`")

    if user_msgs:
        sections.extend(
            [
                "",
                "## Initial Request",
                _clip(_redact_sensitive(user_msgs[0]), 2200),
            ]
        )
        if len(user_msgs) > 1:
            sections.extend(["", "## Recent User Requests"])
            for idx, msg in enumerate(user_msgs[-5:], start=1):
                sections.append(f"{idx}. {_clip(_redact_sensitive(msg), 700)}")

    interrupted = (last_user_input or "").strip()
    if interrupted and (not user_msgs or interrupted != user_msgs[-1].strip()):
        sections.extend(
            [
                "",
                "## Interrupted User Request",
                _clip(_redact_sensitive(interrupted), 1800),
            ]
        )

    if last_assistant:
        sections.extend(
            [
                "",
                "## Last Assistant Progress / Reply",
                _clip(_redact_sensitive(last_assistant), 3800),
            ]
        )

    if touched_files:
        sections.extend(["", "## Recently Modified Files"])
        for fp in touched_files[-20:]:
            sections.append(f"- `{fp}`")

    if artifacts:
        sections.extend(["", "## Existing Session Artifacts (Readable Directly)"])
        for art in artifacts:
            sections.append(f"- `{art}`")

    if git_snap:
        sections.extend(["", "## Workspace Git Status", "```text", git_snap, "```"])

    sections.extend(
        [
            "",
            "## Continuation Instructions",
            "- Do NOT repeat work that is already complete.",
            "- Verify current files/git status if needed, then pick up directly from the interrupted step.",
        ]
    )

    body = "\n".join(sections) + "\n"
    if len(body) > MAX_BRIEF_CHARS:
        body = body[: MAX_BRIEF_CHARS - 32].rstrip() + "\n\n*(truncated at 16KB)*\n"

    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", eff_conv_id or "")[:36].strip("-")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    fname = f"handoff-{slug or stamp}-{os.getpid()}.md"
    return _atomic_write_text(out_dir / fname, body, mode=0o600)


def build_continuation_prompt(brief_path: Path, last_user_input: str = "") -> str:
    """Build the continuation prompt passed to the replacement Antigravity seat."""
    prompt = (
        f"Continuing seamlessly from an account handoff (the previous Antigravity seat hit its usage limit). "
        f"First read the handoff brief at {brief_path} to recover the full goal, progress, touched files, "
        f"and workspace state. Acknowledge the handoff in one short line, then immediately continue the "
        f"interrupted task without repeating already-completed work."
    )
    cleaned = _clip(_redact_sensitive(last_user_input or ""), 400)
    if cleaned:
        prompt += f"\n\nInterrupted request to continue:\n{cleaned}"
    return prompt


def default_hook_command() -> str:
    if DEFAULT_HOOK_BIN.is_file() and os.access(DEFAULT_HOOK_BIN, os.X_OK):
        return str(DEFAULT_HOOK_BIN)
    project_root = Path(__file__).resolve().parent.parent
    return f"/usr/bin/env PYTHONPATH={project_root} /usr/bin/python3 -m hub.agy_handoff hook"


def ensure_seat_hooks(home_dir: Path, hook_cmd: str | None = None) -> Path:
    """Non-destructively upsert our Stop hook into `$home_dir/.gemini/config/hooks.json`."""
    hooks_path = Path(home_dir) / ".gemini/config/hooks.json"
    existing: dict[str, Any] = {}
    if hooks_path.is_file():
        try:
            loaded = json.loads(hooks_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing = loaded
        except (OSError, json.JSONDecodeError):
            # Refuse to overwrite a corrupt user hooks.json silently; back it up first.
            backup = hooks_path.with_suffix(".json.bak")
            try:
                if not backup.exists():
                    backup.write_bytes(hooks_path.read_bytes())
            except OSError:
                pass
            existing = {}

    cmd = hook_cmd or default_hook_command()
    desired = {
        "Stop": [
            {
                "type": "command",
                "command": cmd,
                "timeout": 10,
            }
        ]
    }
    if existing.get(HOOK_KEY) == desired:
        return hooks_path

    merged = dict(existing)
    merged[HOOK_KEY] = desired
    _atomic_write_text(hooks_path, json.dumps(merged, ensure_ascii=False, indent=2) + "\n", mode=0o600)
    return hooks_path


def sync_all_seat_hooks(registry_path: Path | None = None, hook_cmd: str | None = None) -> list[Path]:
    """Install/update our Stop hook for every registered Antigravity seat."""
    reg_file = registry_path or AGY_REGISTRY_PATH
    homes: list[Path] = [Path.home()]
    if reg_file.is_file():
        try:
            data = json.loads(reg_file.read_text(encoding="utf-8"))
            for prof in (data.get("profiles") or []) if isinstance(data, dict) else []:
                if not isinstance(prof, dict):
                    continue
                if prof.get("mode") == "default":
                    h = Path.home()
                elif prof.get("home_dir"):
                    h = Path(str(prof["home_dir"]))
                else:
                    continue
                if h not in homes:
                    homes.append(h)
        except (OSError, json.JSONDecodeError):
            pass

    updated: list[Path] = []
    for home in homes:
        try:
            if home == Path.home() or home.is_dir():
                updated.append(ensure_seat_hooks(home, hook_cmd=hook_cmd))
        except OSError:
            continue
    return updated


def find_latest_workspace_conversation(
    cwd: str,
    seats: list[tuple[str, str, Path]],
) -> dict[str, Any] | None:
    """Find the most recently modified conversation in `cwd` across `(seat_id, seat_name, home_path)`."""
    target = os.path.realpath(cwd)
    best: dict[str, Any] | None = None

    for seat_id, seat_name, home in seats:
        for subdir in ("antigravity-cli", "antigravity"):
            db_path = home / ".gemini" / subdir / "conversation_summaries.db"
            if not db_path.is_file():
                continue
            try:
                conn = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True, timeout=1.0)
            except sqlite3.Error:
                continue
            try:
                rows = conn.execute(
                    "SELECT conversation_id, title, workspace_uris, last_modified_time "
                    "FROM conversation_summaries ORDER BY last_modified_time DESC LIMIT 80"
                ).fetchall()
            except sqlite3.Error:
                rows = []
            finally:
                conn.close()

            for cid, title, uris, modified in rows:
                try:
                    ws_list = json.loads(uris)
                except (TypeError, ValueError):
                    continue
                hit = any(
                    isinstance(u, str)
                    and u.startswith("file://")
                    and os.path.realpath(unquote(urlparse(u).path)) == target
                    for u in (ws_list if isinstance(ws_list, list) else [])
                )
                if hit and isinstance(modified, str) and (best is None or modified > best["modified"]):
                    brain_dir = home / ".gemini" / subdir / "brain" / str(cid)
                    best = {
                        "seat_id": seat_id,
                        "seat_name": seat_name,
                        "seat_home": home,
                        "conversation_id": str(cid),
                        "title": str(title or ""),
                        "modified": modified,
                        "artifact_dir": brain_dir if brain_dir.is_dir() else None,
                        "transcript_path": (
                            brain_dir / ".system_generated/logs/transcript.jsonl"
                            if (brain_dir / ".system_generated/logs/transcript.jsonl").is_file()
                            else None
                        ),
                    }
    return best


def is_print_mode_args(agy_args: list[str]) -> bool:
    """True when `agy_args` invokes non-interactive print mode (`-p` / `--print` / `--prompt`)."""
    i = 0
    while i < len(agy_args):
        arg = agy_args[i]
        if arg == "--" or not arg.startswith("-"):
            break
        name, has_val, _ = arg.partition("=")
        bare = name[2:] if name.startswith("--") else name[1:]
        if bare in _PRINT_VALUE_FLAGS:
            return True
        if not has_val and bare in (_KEEP_VALUE_FLAGS | _STRIP_VALUE_FLAGS):
            i += 2
        else:
            i += 1
    return False


def rewrite_args_for_handoff(
    agy_args: list[str],
    continuation_prompt: str,
    *,
    is_print_mode: bool,
) -> list[str]:
    """Preserve session options (model/effort/mode/add-dir/etc.) and swap in the handoff prompt."""
    kept: list[str] = []
    i = 0
    while i < len(agy_args):
        arg = agy_args[i]
        if arg == "--":
            break
        if not arg.startswith("-"):
            # Positional initial prompt from the prior attempt; replaced by continuation_prompt.
            break
        name, has_val, _ = arg.partition("=")
        bare = name[2:] if name.startswith("--") else name[1:]
        if bare in _STRIP_VALUE_FLAGS or bare in _PRINT_VALUE_FLAGS:
            i += 1 if has_val else 2
            continue
        if bare in _STRIP_BOOL_FLAGS:
            i += 1
            continue
        if bare in _KEEP_VALUE_FLAGS:
            kept.append(arg)
            if not has_val and i + 1 < len(agy_args):
                kept.append(agy_args[i + 1])
                i += 2
            else:
                i += 1
            continue
        kept.append(arg)
        i += 1

    if is_print_mode:
        kept.extend(["-p", continuation_prompt])
    else:
        kept.extend(["-i", continuation_prompt])
    return kept


def _scheduler_post(port: int, path: str, body: dict[str, Any], timeout: float = 2.5) -> tuple[int, dict[str, Any]] | None:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        conn.request("POST", path, body=raw, headers={"Host": f"127.0.0.1:{port}", "Content-Type": "application/json"})
        resp = conn.getresponse()
        data = json.loads(resp.read().decode("utf-8") or "{}")
        return resp.status, data if isinstance(data, dict) else {}
    except Exception:
        return None
    finally:
        conn.close()


def _proc_parent_and_comm(pid: int) -> tuple[int, str] | None:
    try:
        raw = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    lparen = raw.find("(")
    rparen = raw.rfind(")")
    if lparen < 0 or rparen <= lparen:
        return None
    comm = raw[lparen + 1 : rparen]
    rest = raw[rparen + 2 :].split()
    if len(rest) < 2:
        return None
    try:
        ppid = int(rest[1])
    except ValueError:
        return None
    return ppid, comm


def find_ancestor_agy_pid(*, supervisor_pid: int | None = None, start_pid: int | None = None) -> int | None:
    """Walk up `/proc` from the Stop hook to locate the enclosing `agy.real` process."""
    cur = start_pid if start_pid is not None else os.getpid()
    own_pid = cur
    last_before_supervisor: int | None = None
    visited: set[int] = set()

    for _ in range(24):
        if cur <= 1 or cur in visited:
            break
        visited.add(cur)
        info = _proc_parent_and_comm(cur)
        if info is None:
            break
        ppid, comm = info
        if cur != own_pid:
            if comm in ("agy.real", "agy"):
                return cur
            if supervisor_pid and ppid == supervisor_pid:
                last_before_supervisor = cur
                break
        if supervisor_pid and cur == supervisor_pid:
            break
        cur = ppid

    return last_before_supervisor


def run_stop_hook(
    stdin_text: str | None = None,
    *,
    env: Mapping[str, str] | None = None,
    post_fn: Any = None,
    kill_fn: Any = None,
    find_pid_fn: Any = None,
) -> dict[str, Any]:
    """Handle Antigravity's native `Stop` hook event for automatic quota-limit failover.

    Returns a diagnostic dict (for tests); CLI entrypoint always emits `{}` on stdout.
    """
    active_env = os.environ if env is None else env
    if active_env.get("AI_HUB_AGY_RELAY") != "1":
        return {"action": "skip", "reason": "not_relayed"}

    handoff_file_raw = str(active_env.get("AI_HUB_AGY_HANDOFF_FILE") or "").strip()
    seat_id = str(active_env.get("AI_HUB_AGY_SEAT_ID") or "").strip()
    if not handoff_file_raw or not seat_id:
        return {"action": "skip", "reason": "missing_env"}

    handoff_file = Path(handoff_file_raw)
    if handoff_file.exists():
        return {"action": "skip", "reason": "already_triggered"}

    raw_in = stdin_text if stdin_text is not None else sys.stdin.read()
    try:
        event = json.loads(raw_in or "{}")
    except json.JSONDecodeError:
        return {"action": "skip", "reason": "invalid_json"}
    if not isinstance(event, dict):
        return {"action": "skip", "reason": "invalid_payload"}

    term_reason = str(event.get("terminationReason") or "").upper()
    if term_reason == "USER_CANCELED":
        return {"action": "skip", "reason": "user_canceled"}

    error_text = str(event.get("error") or "")
    if not is_quota_limit_error(error_text):
        return {"action": "skip", "reason": "not_quota_limit"}

    try:
        port = int(active_env.get("AI_HUB_AGY_SCHED_PORT") or "4319")
    except ValueError:
        port = 4319

    tried = [s.strip() for s in str(active_env.get("AI_HUB_AGY_TRIED_SEATS") or "").split(",") if s.strip()]
    exclude_ids = list(dict.fromkeys([*tried, seat_id]))
    model_name = str(event.get("modelName") or "").strip() or None
    strategy = str(active_env.get("AI_HUB_AGY_STRATEGY") or "").strip() or None

    poster = post_fn or _scheduler_post
    poster(
        port,
        "/api/mark-limited",
        {
            "account_id": seat_id,
            "cooldown_sec": DEFAULT_COOLDOWN_SECONDS,
            "reason": _clip(_redact_sensitive(error_text), 180),
        },
    )

    pick_res = poster(
        port,
        "/api/pick",
        {
            "strategy": strategy,
            "model": model_name,
            "exclude_ids": exclude_ids,
        },
    )
    if not pick_res or pick_res[0] != 200 or not pick_res[1].get("ok"):
        return {"action": "no_replacement", "seat_id": seat_id, "exclude_ids": exclude_ids}

    target_acc = pick_res[1].get("account") or {}
    payload = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "reason": "quota_limit",
        "source_seat_id": seat_id,
        "source_seat_name": str(active_env.get("AI_HUB_AGY_SEAT_NAME") or seat_id),
        "source_home": str(active_env.get("AI_HUB_AGY_SEAT_HOME") or Path.home()),
        "target_seat_id": str(target_acc.get("id") or ""),
        "target_seat_name": str(target_acc.get("name") or ""),
        "conversation_id": str(event.get("conversationId") or ""),
        "transcript_path": str(event.get("transcriptPath") or ""),
        "artifact_dir": str(event.get("artifactDirectoryPath") or ""),
        "last_user_input": str(event.get("lastUserInput") or ""),
        "model": model_name or "",
        "cwd": str(event.get("cwd") or os.getcwd()),
        "error": _clip(_redact_sensitive(error_text), 300),
    }
    _atomic_write_text(handoff_file, json.dumps(payload, ensure_ascii=False, indent=2) + "\n", mode=0o600)

    sup_raw = str(active_env.get("AI_HUB_AGY_SUPERVISOR_PID") or "").strip()
    sup_pid = int(sup_raw) if sup_raw.isdigit() else None
    finder = find_pid_fn or find_ancestor_agy_pid
    target_pid = finder(supervisor_pid=sup_pid)
    signaler = kill_fn or os.kill
    signaled = False
    if target_pid and target_pid > 1 and target_pid != os.getpid() and target_pid != sup_pid:
        try:
            signaler(target_pid, signal.SIGTERM)
            signaled = True
        except OSError:
            signaled = False

    return {
        "action": "handoff",
        "source_seat_id": seat_id,
        "target_seat_id": payload["target_seat_id"],
        "handoff_file": str(handoff_file),
        "signaled_pid": target_pid if signaled else None,
    }


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    cmd = args[0] if args else "hook"
    if cmd == "hook":
        try:
            run_stop_hook()
        except Exception:
            pass
        # Antigravity Stop hook expects valid protojson on stdout and exit 0.
        sys.stdout.write("{}\n")
        sys.stdout.flush()
        return 0
    if cmd == "sync-hooks":
        paths = sync_all_seat_hooks()
        for p in paths:
            print(f"[AGU] 已同步自动接续 Hook: {p}")
        return 0
    print("Usage: python3 -m hub.agy_handoff <hook|sync-hooks>", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
