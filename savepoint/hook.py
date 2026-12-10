"""`savepoint hook <claude-code|codex>`: auto-savepoint from an agent hook.

Claude Code and Codex both pass a JSON event on stdin (`session_id`,
`transcript_path`, `cwd`, `hook_event_name`, plus per-event fields such
as `error` for Claude Code's `StopFailure` or `trigger` for
`PreCompact`). Codex's older `notify` program gets the JSON as its last
argument instead; that works too.

The hook records an `--auto` savepoint from git + the transcript, and:
  - always exits 0, so it can never block or fail the agent;
  - never writes to stdout (a `PreCompact` hook's stdout would be fed to
    the compaction prompt); problems go to stderr.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from . import manage, transcripts
from .snapshot import take_snapshot

_EVENT_FIELDS = ("error", "reason", "trigger")


def _read_event(payload: str | None, stdin) -> dict:
    text = payload
    if text is None and stdin is not None and not stdin.isatty():
        text = stdin.read()
    if not text or not text.strip():
        return {}
    try:
        data = json.loads(text)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def run_hook(agent: str, payload: str | None = None, stdin=None,
             keep_auto: int | None = None) -> int:
    fmt = transcripts.agent_name(agent) or agent
    try:
        data = _read_event(payload, stdin if stdin is not None else sys.stdin)
        cwd = data.get("cwd") or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
        if not Path(cwd).is_dir():
            cwd = os.getcwd()
        name = data.get("hook_event_name") or data.get("type")
        event = {"source": f"{fmt}-hook", "name": name}
        for key in _EVENT_FIELDS:
            if data.get(key):
                event[key] = data[key]
        if data.get("error_details"):
            event["detail"] = data["error_details"]
        last = data.get("last_assistant_message") or data.get("last-assistant-message")
        if isinstance(last, str) and last.strip():
            if name == "StopFailure":
                event.setdefault("detail", last)   # it holds the API error text
            else:
                event["last_assistant_message"] = last
        transcript = data.get("transcript_path") or None
        if transcript is None and fmt in transcripts.FORMATS:
            transcript = fmt    # e.g. Codex `notify`: locate the newest rollout
        result = take_snapshot(Path(cwd), auto=True, agent=fmt,
                               transcript=transcript, event=event)
        for msg in result.messages:
            if msg.startswith("warning"):
                print(f"savepoint hook: {msg}", file=sys.stderr)
        if keep_auto:
            manage.prune(Path(cwd), keep_auto, auto_only=True)
    except Exception as e:  # noqa: BLE001 - a hook must never break the agent
        print(f"savepoint hook: {type(e).__name__}: {e}", file=sys.stderr)
    return 0
