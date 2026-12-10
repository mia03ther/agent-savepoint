"""CLI for agent-savepoint.

    savepoint snapshot [--goal G] [--plan STEP]... [--decisions D]...
                       [--open Q]... [--resolve Q]... [--done N]...
                       [--doing N]... [--transcript PATH|claude|codex]
                       [--agent A] [--base REV] [--auto] [--note N]
                       [--exit-code N]
    savepoint verify   [--savepoint DIR] [--json]
    savepoint compress [--savepoint DIR] [--budget N]
    savepoint resume   --into claude|codex [--savepoint DIR] [--budget N]
                       [--exec] [--no-launch] [-- AGENT_ARGS...]
    savepoint list     [--json]
    savepoint prune    --keep N [--auto-only] [--dry-run]
    savepoint transcript PATH|claude|codex [--json]
    savepoint hook     claude-code|codex [PAYLOAD] [--keep-auto N]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import __version__, manage, transcripts, util
from . import compress as compress_mod
from . import hook as hook_mod
from . import resume as resume_mod
from . import snapshot as snapshot_mod
from . import verify as verify_mod


def _split_args(values) -> list[str]:
    out: list[str] = []
    for v in values or []:
        out += [part.strip() for part in v.splitlines() if part.strip()]
    return out


def _positive(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return value


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="savepoint",
        description="Save point for long agent tasks.",
    )
    p.add_argument("--version", action="version",
                   version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("snapshot", help="record a savepoint")
    s.add_argument("--goal")
    s.add_argument("--plan", action="append",
                   help='one plan step (repeatable, or newline-separated); '
                        'prefix "[x] ", "[~] " or "[ ] " to set its status')
    s.add_argument("--decisions", action="append",
                   help="one decision (repeatable); with --auto it is added "
                        "to the inherited ones")
    s.add_argument("--open", action="append", dest="open_questions",
                   help="one open question (repeatable); added with --auto")
    s.add_argument("--resolve", action="append",
                   help="remove an open question, by its text or number")
    s.add_argument("--done", action="append", metavar="N",
                   help="mark plan step N completed (1-based; repeatable or 1,2,3)")
    s.add_argument("--doing", action="append", metavar="N",
                   help="mark plan step N in progress")
    s.add_argument("--agent", help="which agent produced this savepoint")
    s.add_argument("--transcript", metavar="PATH|claude|codex",
                   help="native transcript to import; `claude` or `codex` "
                        "finds the newest one for this repo")
    s.add_argument("--base", metavar="REV",
                   help="commit the task started from (default: inherited, "
                        "or HEAD for a new task)")
    s.add_argument("--auto", action="store_true",
                   help="inherit goal/plan/decisions/questions from the "
                        "previous savepoint; skip writing if nothing changed")
    s.add_argument("--note")
    s.add_argument("--exit-code", type=int,
                   help="exit code of the agent process (wrapper scripts)")

    v = sub.add_parser("verify", help="check savepoint vs real files")
    v.add_argument("--savepoint", type=Path)
    v.add_argument("--json", action="store_true")

    c = sub.add_parser("compress", help="compress savepoint to a token budget")
    c.add_argument("--savepoint", type=Path)
    c.add_argument("--budget", type=_positive, default=2000,
                   help="token budget (default 2000; ~4 Latin chars or ~1 "
                        "CJK char per token)")

    r = sub.add_parser("resume", help="resume the savepoint in another agent")
    r.add_argument("--into", required=True, choices=["claude", "codex"])
    r.add_argument("--savepoint", type=Path)
    r.add_argument("--budget", type=_positive,
                   help="put the compressed savepoint in the prompt")
    r.add_argument("--exec", action="store_true", dest="exec_mode",
                   help="headless run (claude -p / codex exec) instead of "
                        "an interactive session")
    r.add_argument("--no-launch", action="store_true",
                   help="only write the resume prompt, do not launch")
    r.add_argument("agent_args", nargs="*", metavar="AGENT_ARGS",
                   help="extra arguments for the agent CLI, after `--`")

    ls = sub.add_parser("list", help="list savepoints, oldest first")
    ls.add_argument("--json", action="store_true")

    pr = sub.add_parser("prune", help="delete old savepoints")
    pr.add_argument("--keep", type=_positive, required=True,
                    help="how many of the newest savepoints to keep")
    pr.add_argument("--auto-only", action="store_true",
                    help="only delete auto savepoints; never manual ones")
    pr.add_argument("--dry-run", action="store_true")

    t = sub.add_parser("transcript",
                       help="show what the importer extracts from a transcript")
    t.add_argument("source", metavar="PATH|claude|codex")
    t.add_argument("--json", action="store_true")

    h = sub.add_parser("hook", help="auto-savepoint from an agent hook "
                                    "(reads the hook event JSON on stdin)")
    h.add_argument("agent", choices=["claude-code", "claude", "codex"])
    h.add_argument("payload", nargs="?",
                   help="event JSON as an argument (Codex `notify`)")
    h.add_argument("--keep-auto", type=_positive, metavar="N",
                   help="then prune auto savepoints down to the newest N")
    return p


def _print_session(session: dict) -> None:
    stats = session.get("stats") or {}
    def row(label, value):
        print(f"{label + ':':<13}{value}")

    row("format", session.get("format"))
    row("session", session.get("session_id"))
    row("path", session.get("path"))
    for key in ("cwd", "git_branch", "git_commit", "model", "started_at", "ended_at"):
        if session.get(key):
            row(key.replace("_", " "), session[key])
    row("end state", str(session.get("end_state"))
        + (f" — {session['end_detail']}" if session.get("end_detail") else ""))
    for key, label in (("first_prompt", "first prompt"), ("last_prompt", "last prompt"),
                       ("last_agent_message", "last agent message")):
        if session.get(key):
            print(f"{label}: {util.clip(' '.join(session[key].split()), 160)}")
    todos = session.get("todos") or []
    if todos:
        print(f"todos ({session.get('todo_source')}):")
        marks = {"completed": "[x]", "in_progress": "[~]", "pending": "[ ]"}
        for t in todos:
            print(f"  {marks.get(t.get('status'), '[?]')} {util.clip(t['text'], 120)}")
    files = session.get("files_edited") or []
    if files:
        print(f"files edited ({len(files)}): " + ", ".join(files[:20])
              + (" ..." if len(files) > 20 else ""))
    row("stats", ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in stats.items()))


def _transcript_cmd(cwd: Path, source: str, as_json: bool) -> int:
    root = util.git_root(cwd) or cwd
    try:
        path = transcripts.resolve_transcript(source, root)
        session = transcripts.parse_transcript(path, root)
    except (transcripts.TranscriptError, OSError) as e:
        print(str(e), file=sys.stderr)
        return 2
    if as_json:
        print(json.dumps(session, ensure_ascii=False, indent=2))
    else:
        _print_session(session)
    return 0


def main(argv=None) -> int:
    try:
        return _main(argv)
    except BrokenPipeError:
        # Output piped into `head` or similar: exit quietly, no traceback.
        try:
            devnull = os.open(os.devnull, os.O_WRONLY)
            os.dup2(devnull, sys.stdout.fileno())
        except OSError:
            pass
        return 1


def _main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    cwd = Path.cwd()
    if args.command == "snapshot":
        event = None
        if args.exit_code is not None:
            event = {"source": "wrapper", "name": "exit", "exit_code": args.exit_code}
        try:
            result = snapshot_mod.take_snapshot(
                cwd,
                goal=args.goal,
                plan=_split_args(args.plan),
                decisions=_split_args(args.decisions),
                open_questions=_split_args(args.open_questions),
                agent=args.agent,
                transcript=args.transcript,
                auto=args.auto,
                note=args.note,
                resolve=_split_args(args.resolve),
                done=args.done,
                doing=args.doing,
                base=args.base,
                event=event,
            )
        except snapshot_mod.SnapshotError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        for msg in result.messages:
            if msg.startswith("warning"):
                print(msg, file=sys.stderr)
        if not result.written:
            print(f"savepoint unchanged: {result.dir}")
            return 0
        out_dir = result.dir
        print(f"savepoint written: {out_dir}")
        for msg in result.messages:
            if not msg.startswith("warning"):
                print(f"  {msg}")
        print(f"  {out_dir / 'HANDOFF.md'}")
        print(f"  {out_dir / 'handoff.json'}")
        return 0
    if args.command == "verify":
        return verify_mod.verify(cwd, args.savepoint, as_json=args.json)
    if args.command == "compress":
        return compress_mod.compress(cwd, args.savepoint, args.budget)
    if args.command == "resume":
        return resume_mod.resume(cwd, args.into, args.savepoint,
                                 launch=not args.no_launch, budget=args.budget,
                                 exec_mode=args.exec_mode,
                                 agent_args=args.agent_args)
    if args.command == "list":
        return manage.list_cmd(cwd, as_json=args.json)
    if args.command == "prune":
        return manage.prune_cmd(cwd, args.keep, args.auto_only, args.dry_run)
    if args.command == "transcript":
        return _transcript_cmd(cwd, args.source, args.json)
    if args.command == "hook":
        return hook_mod.run_hook(args.agent, args.payload,
                                 keep_auto=args.keep_auto)
    return 2


if __name__ == "__main__":
    sys.exit(main())
