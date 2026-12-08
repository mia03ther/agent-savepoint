"""CLI for agent-savepoint.

    savepoint snapshot [--goal ...] [--plan ...] [--decisions ...]
                        [--open ...] [--agent ...] [--transcript ...]
                        [--auto] [--note ...]
    savepoint verify [--savepoint <dir>]
    savepoint compress [--savepoint <dir>] [--budget N]
    savepoint resume --into <claude|codex> [--savepoint <dir>]
                      [--no-launch]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__, compress as compress_mod
from . import resume as resume_mod
from . import snapshot as snapshot_mod
from . import verify as verify_mod


def _split_args(values) -> list[str]:
    out: list[str] = []
    for v in values or []:
        out += [part.strip() for part in v.splitlines() if part.strip()]
    return out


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
                   help="one plan step (repeatable, or newline-separated)")
    s.add_argument("--decisions", action="append",
                   help="one decision (repeatable, or newline-separated)")
    s.add_argument("--open", action="append", dest="open_questions",
                   help="one open question (repeatable)")
    s.add_argument("--agent", help="which agent produced this savepoint")
    s.add_argument("--transcript", help="transcript path, recorded not parsed")
    s.add_argument("--auto", action="store_true",
                   help="reuse previous goal/plan/decisions; refresh files")
    s.add_argument("--note")

    v = sub.add_parser("verify", help="check savepoint vs real files")
    v.add_argument("--savepoint", type=Path)

    c = sub.add_parser("compress", help="compress savepoint to a token budget")
    c.add_argument("--savepoint", type=Path)
    c.add_argument("--budget", type=int, default=2000,
                   help="token budget (default 2000, ~4 chars/token)")

    r = sub.add_parser("resume", help="resume the savepoint in another agent")
    r.add_argument("--into", required=True, choices=["claude", "codex"])
    r.add_argument("--savepoint", type=Path)
    r.add_argument("--no-launch", action="store_true",
                   help="only write the resume prompt, do not launch")
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    cwd = Path.cwd()
    if args.command == "snapshot":
        out_dir = snapshot_mod.snapshot(
            cwd,
            goal=args.goal,
            plan=_split_args(args.plan),
            decisions=_split_args(args.decisions),
            open_questions=_split_args(args.open_questions),
            agent=args.agent,
            transcript=args.transcript,
            auto=args.auto,
            note=args.note,
        )
        print(f"savepoint written: {out_dir}")
        print(f"  {out_dir / 'HANDOFF.md'}")
        print(f"  {out_dir / 'handoff.json'}")
        return 0
    if args.command == "verify":
        return verify_mod.verify(cwd, args.savepoint)
    if args.command == "compress":
        return compress_mod.compress(cwd, args.savepoint, args.budget)
    if args.command == "resume":
        return resume_mod.resume(cwd, args.into, args.savepoint,
                                 launch=not args.no_launch)
    return 2


if __name__ == "__main__":
    sys.exit(main())
