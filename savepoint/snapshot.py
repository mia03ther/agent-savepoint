"""`savepoint snapshot`: record a portable savepoint.

Writes `.savepoint/<timestamp>-<slug>/HANDOFF.md` (human-readable) and
`handoff.json` (machine-readable, schema v2). `handoff.json` is written
last and both files are written atomically, so a savepoint directory
either is complete or is ignored.

Fields: goal, plan (with per-step status), files touched since the task
base commit (each with sha256, split into committed / uncommitted),
decisions, open questions, repo context, and - when a native transcript
is given - what the importer extracted from it (see `transcripts`).

`--auto` reuses the previous savepoint's goal / plan / decisions /
questions and refreshes everything else. Hooks call it after every
turn, so the agent never has to remember to save anything.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from . import transcripts, util
from .render import render_handoff
from .transcripts.common import TEXT_LIMIT, classify_api_error, clean

__all__ = ["SnapshotError", "SnapshotResult", "render_handoff", "snapshot",
           "take_snapshot"]

GOAL_LIMIT = 500


class SnapshotError(Exception):
    pass


@dataclass
class SnapshotResult:
    dir: Path
    record: dict
    written: bool = True
    messages: list[str] = field(default_factory=list)


def _slug(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:40].strip("-") or "task"


def _git_branch(root: Path) -> str | None:  # kept for backward compatibility
    return util.git_branch(root)


def _plan_from_args(plan) -> list[dict]:
    steps = []
    for item in plan or []:
        if isinstance(item, str):
            step = util.parse_plan_step(item)
            if step["text"]:
                steps.append(step)
        else:
            steps += util.normalize_plan([item])
    return steps


def _pick_goal(goal, prev: dict | None, session: dict | None):
    if goal:
        return goal, "user"
    same_session = bool(prev and session and (prev.get("session") or {})
                        .get("session_id") == session.get("session_id"))
    first_prompt = (session or {}).get("first_prompt")
    if prev and prev.get("goal"):
        stale = prev.get("goal_source") == "transcript" and first_prompt \
            and not same_session
        if not stale:
            return prev["goal"], prev.get("goal_source") or "user"
    if first_prompt:
        return util.clip(first_prompt, GOAL_LIMIT), "transcript"
    return None, None


def _pick_plan(plan, prev: dict | None, session: dict | None):
    if plan:
        return _plan_from_args(plan), "user"
    todos = (session or {}).get("todos") or []
    if prev and prev.get("plan") and prev.get("plan_source") in (None, "user"):
        return [dict(s) for s in prev["plan"]], "user"
    if todos:
        return [dict(s) for s in todos], "transcript"
    if prev and prev.get("plan"):
        return [dict(s) for s in prev["plan"]], prev.get("plan_source")
    return [], None


def _parse_indices(values, what: str) -> list[int]:
    out = []
    for v in values or []:
        for part in str(v).replace(",", " ").split():
            if not part.isdigit() or int(part) < 1:
                raise SnapshotError(f"--{what} expects plan step numbers (1-based), got {part!r}")
            out.append(int(part))
    return out


def _apply_progress(plan: list[dict], done, doing) -> list[dict]:
    for what, status in (("done", "completed"), ("doing", "in_progress")):
        for n in _parse_indices(done if what == "done" else doing, what):
            if n > len(plan):
                raise SnapshotError(
                    f"--{what} {n}: the plan only has {len(plan)} step(s)")
            plan[n - 1]["status"] = status
    if any(s.get("status") for s in plan):
        for s in plan:
            s["status"] = s.get("status") or "pending"
    return plan


def _resolve_questions(questions: list[str], resolve) -> tuple[list[str], list[str]]:
    remaining = list(questions)
    unmatched = []
    drop: set[int] = set()
    for token in resolve or []:
        token = str(token).strip()
        if token.isdigit() and 1 <= int(token) <= len(remaining):
            drop.add(int(token) - 1)
            continue
        hits = [i for i, q in enumerate(remaining)
                if q.strip().lower() == token.lower()]
        if hits:
            drop.update(hits)
        else:
            unmatched.append(token)
    return [q for i, q in enumerate(remaining) if i not in drop], unmatched


def _load_session(transcript, root: Path, messages: list[str]):
    """-> (transcript path string or None, session dict or None)."""
    if not transcript:
        return None, None
    try:
        path = transcripts.resolve_transcript(str(transcript), root)
    except transcripts.TranscriptError as e:
        messages.append(f"warning: {e}")
        is_path = transcripts.agent_name(str(transcript)) is None
        return (str(transcript) if is_path else None), None
    try:
        session = transcripts.parse_transcript(path, root)
    except (transcripts.TranscriptError, OSError) as e:
        messages.append(f"warning: could not parse transcript: {e}")
        return str(path), None
    return str(path), session


def _normalize_event(event: dict | None) -> dict | None:
    if not event:
        return None
    out = {}
    for key in ("source", "name", "error", "reason", "trigger", "exit_code"):
        if event.get(key) not in (None, ""):
            out[key] = event[key]
    detail = event.get("detail")
    if detail:
        out["detail"] = clean(str(detail), 300)
    if event.get("last_assistant_message"):
        out["last_assistant_message"] = clean(event["last_assistant_message"], TEXT_LIMIT)
    return out or None


def _apply_event(session: dict | None, event: dict | None) -> None:
    """Hook events know things the transcript may not have flushed yet."""
    if not session or not event:
        return
    if event.get("error"):
        detail = event.get("detail") or event.get("last_assistant_message")
        session["end_state"] = classify_api_error(event["error"], detail)
        session["end_detail"] = clean(
            f"{event['error']}: {detail}" if detail else str(event["error"]), 300)
    elif event.get("name") in ("Stop", "agent-turn-complete"):
        session["end_state"] = "turn_complete"
        if event.get("last_assistant_message"):
            session["last_agent_message"] = event["last_assistant_message"]


def _pick_base(root: Path, base_arg, latest: dict | None, same_task: bool,
               session: dict | None, head: str | None) -> str | None:
    if base_arg:
        sha = util.git_resolve(root, base_arg)
        if not sha:
            raise SnapshotError(f"--base {base_arg!r} is not a commit in this repo")
        return sha
    if same_task and latest:
        repo = latest.get("repo") or {}
        # v1 savepoints had no base; their HEAD is the best stand-in.
        inherited = repo.get("base") or (repo.get("head")
                                         if latest.get("schema_version") == 1 else None)
        sha = util.git_resolve(root, inherited)
        if sha:
            return sha
    sha = util.git_resolve(root, (session or {}).get("git_commit"))
    return sha or head


def _fingerprint(record: dict) -> str:
    rec = util.normalize_record(record)
    for key in ("id", "created_at"):
        rec.pop(key, None)
    return json.dumps(rec, sort_keys=True, ensure_ascii=False, default=str)


def take_snapshot(cwd: Path, goal=None, plan=None, decisions=None,
                  open_questions=None, agent=None, transcript=None,
                  auto=False, note=None, *, resolve=None, done=None,
                  doing=None, base=None, event=None) -> SnapshotResult:
    cwd = Path(cwd)
    root = util.git_root(cwd) or cwd
    messages: list[str] = []

    latest_dir = util.latest_savepoint(root)
    latest = None
    if latest_dir is not None:
        try:
            latest = util.load_record(latest_dir)
        except (OSError, ValueError) as e:
            messages.append(f"warning: ignoring unreadable savepoint {latest_dir.name}: {e}")
    prev = latest if auto else None

    transcript_path, session = _load_session(transcript, root, messages)
    event = _normalize_event(event)
    _apply_event(session, event)

    goal, goal_source = _pick_goal(goal, prev, session)
    plan_steps, plan_source = _pick_plan(plan, prev, session)
    plan_steps = _apply_progress(plan_steps, done, doing)

    decisions_out = util.dedupe((prev or {}).get("decisions", []) + list(decisions or []))
    questions = util.dedupe((prev or {}).get("open_questions", []) + list(open_questions or []))
    questions, unmatched = _resolve_questions(questions, resolve)
    for token in unmatched:
        messages.append(f"warning: --resolve {token!r} matched no open question")

    head = util.git_head_sha(root)
    same_task = bool(auto or not goal or not latest or goal == latest.get("goal")
                     or goal_source != "user")
    base_sha = _pick_base(root, base, latest, same_task, session, head)

    now = datetime.now(timezone.utc)
    record = {
        "schema_version": util.SCHEMA_VERSION,
        "id": None,
        "created_at": now.isoformat().replace("+00:00", "Z"),
        "goal": goal,
        "goal_source": goal_source,
        "plan": plan_steps,
        "plan_source": plan_source,
        "files_touched": util.touched_files(root, base_sha),
        "decisions": decisions_out,
        "open_questions": questions,
        "repo": {
            "root": str(root),
            "branch": util.git_branch(root),
            "head": head,
            "base": base_sha,
        },
        "agent": transcripts.agent_name(agent) or agent or (session or {}).get("format"),
        "transcript": transcript_path,
        "session": session,
        "event": event,
        "note": note,
        "auto": bool(auto),
    }

    if auto and latest is not None and latest_dir is not None \
            and _fingerprint(record) == _fingerprint(latest):
        messages.append(f"no change since {latest_dir.name}; nothing new written")
        return SnapshotResult(latest_dir, latest, written=False, messages=messages)

    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    out_dir = util.create_unique_dir(root / util.SAVEPOINT_DIRNAME,
                                     f"{stamp}-{_slug(goal or 'task')}")
    record["id"] = out_dir.name
    util.write_text_atomic(out_dir / "HANDOFF.md", render_handoff(record))
    util.save_record(out_dir, record)   # last: its presence marks completion
    messages += _summary(record)
    return SnapshotResult(out_dir, record, written=True, messages=messages)


def _summary(record: dict) -> list[str]:
    out = []
    if record.get("goal_source") == "transcript":
        out.append(f"goal (from transcript): {util.clip(record['goal'], 100)}")
    plan = record.get("plan") or []
    if plan:
        done = sum(1 for s in plan if s.get("status") == "completed")
        known = any(s.get("status") for s in plan)
        out.append(f"plan: {len(plan)} step(s)"
                   + (f", {done} done" if known else "")
                   + (" (agent todo list)" if record.get("plan_source") == "transcript" else ""))
    files = record.get("files_touched") or []
    committed = sum(1 for f in files if f.get("state") == "committed")
    out.append(f"files: {len(files) - committed} uncommitted, {committed} committed since base")
    session = record.get("session")
    if session:
        out.append(f"transcript: {session.get('format')} session "
                   f"{(session.get('session_id') or '?')[:8]}, "
                   f"end state: {session.get('end_state')}")
    return out


def snapshot(cwd: Path, goal=None, plan=None, decisions=None,
             open_questions=None, agent=None, transcript=None,
             auto=False, note=None, **kwargs) -> Path:
    """Backward-compatible wrapper: returns the savepoint directory."""
    return take_snapshot(cwd, goal=goal, plan=plan, decisions=decisions,
                         open_questions=open_questions, agent=agent,
                         transcript=transcript, auto=auto, note=note,
                         **kwargs).dir
