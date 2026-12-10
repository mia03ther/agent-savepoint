"""`savepoint list` and `savepoint prune`: look back over savepoints, and
keep the `.savepoint/` directory from growing without bound when a hook
writes one per turn."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

from . import util


def summarize(savepoint_dir: Path) -> dict:
    try:
        rec = util.load_record(savepoint_dir)
    except (OSError, ValueError) as e:
        return {"id": savepoint_dir.name, "dir": str(savepoint_dir), "error": str(e)}
    plan = rec["plan"]
    session = rec.get("session") or {}
    event = rec.get("event") or {}
    return {
        "id": rec.get("id") or savepoint_dir.name,
        "dir": str(savepoint_dir),
        "created_at": rec.get("created_at"),
        "auto": bool(rec.get("auto")),
        "goal": rec.get("goal"),
        "plan_steps": len(plan),
        "plan_done": sum(1 for s in plan if s.get("status") == "completed"),
        "files": len(rec["files_touched"]),
        "agent": rec.get("agent"),
        "end_state": session.get("end_state"),
        "event": event.get("name"),
        "error": None,
    }


def list_cmd(cwd: Path, as_json: bool = False) -> int:
    items = [summarize(d) for d in util.list_savepoints(cwd)]
    if as_json:
        print(json.dumps(items, ensure_ascii=False, indent=2))
        return 0
    if not items:
        print("no savepoints under .savepoint/", file=sys.stderr)
        return 2
    for i, it in enumerate(items):
        if it.get("error"):
            print(f"{it['id']}  (unreadable: {it['error']})")
            continue
        bits = ["auto" if it["auto"] else "manual", f"{it['files']} file(s)"]
        if it["plan_steps"]:
            bits.append(f"plan {it['plan_done']}/{it['plan_steps']} done")
        if it["event"]:
            bits.append(f"event {it['event']}")
        if it["end_state"]:
            bits.append(f"end {it['end_state']}")
        goal = util.clip(" ".join((it["goal"] or "(no goal)").split()), 60)
        latest = "  <- latest" if i == len(items) - 1 else ""
        print(f"{it['id']}  [{', '.join(bits)}]  {goal}{latest}")
    return 0


def prune(cwd: Path, keep: int, auto_only: bool = False,
          dry_run: bool = False) -> list[Path]:
    """Delete all but the newest `keep` savepoints (or auto ones only).

    The newest savepoint is never deleted.
    """
    if keep < 1:
        raise ValueError("--keep must be at least 1")
    found = util.list_savepoints(cwd)
    if not found:
        return []
    base = found[-1].parent.resolve()
    if auto_only:
        candidates = []
        for d in found:
            try:
                if util.load_record(d).get("auto"):
                    candidates.append(d)
            except (OSError, ValueError):
                continue
    else:
        candidates = list(found)
    doomed = candidates[:-keep] if len(candidates) > keep else []
    doomed = [d for d in doomed if d != found[-1]]
    removed = []
    for d in doomed:
        # never follow anything outside .savepoint/
        if d.resolve().parent != base or not (d / "handoff.json").is_file():
            continue
        if not dry_run:
            shutil.rmtree(d)
        removed.append(d)
    return removed


def prune_cmd(cwd: Path, keep: int, auto_only: bool, dry_run: bool) -> int:
    try:
        removed = prune(cwd, keep, auto_only=auto_only, dry_run=dry_run)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2
    verb = "would remove" if dry_run else "removed"
    for d in removed:
        print(f"{verb} {d.name}")
    print(f"{verb} {len(removed)} savepoint(s)")
    return 0
