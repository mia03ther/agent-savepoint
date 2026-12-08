"""`checkpoint snapshot`: record a portable checkpoint.

Writes `.checkpoint/<timestamp>-<slug>/HANDOFF.md` (human-readable) and
`handoff.json` (machine-readable, schema v1).

Fields: goal, plan, files_touched (from `git status`, with sha256),
decisions, open_questions, plus repo context (branch HEAD, agent,
transcript path if given). `--auto` reuses the previous checkpoint's
goal/plan/decisions/questions and only refreshes the file list — this is
what the hooks call after every turn, so the agent never has to
remember to save anything.
"""

from __future__ import annotations

import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from . import util


def _slug(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:40] or "task"


def _git_branch(root: Path) -> str | None:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=root,
            capture_output=True, text=True, timeout=10,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def render_handoff(record: dict) -> str:
    lines = [
        "# Handoff — resume this task",
        "",
        f"**Goal:** {record.get('goal') or '(not set)'}",
        "",
        f"**Checkpoint:** `{record.get('id')}`  •  created "
        f"{record.get('created_at')}  •  agent: {record.get('agent') or '-'}",
        "",
        "## Plan",
        "",
    ]
    plan = record.get("plan") or []
    lines += [f"{i + 1}. {step}" for i, step in enumerate(plan)] or ["(no plan recorded)"]
    lines += ["", "## Files touched", ""]
    files = record.get("files_touched") or []
    if files:
        for f in files:
            sha = (f.get("sha256") or "")[:12]
            lines.append(f"- `{f['path']}` ({f.get('status', '?')})"
                         + (f" sha256:{sha}" if sha else " (deleted/missing)"))
    else:
        lines.append("(no files touched according to git status)")
    lines += ["", "## Decisions", ""]
    decisions = record.get("decisions") or []
    lines += [f"- {d}" for d in decisions] or ["(none recorded)"]
    lines += ["", "## Open questions", ""]
    questions = record.get("open_questions") or []
    lines += [f"- {q}" for q in questions] or ["(none recorded)"]
    lines += ["", "## Resume", "",
              "Run `checkpoint resume --into <claude|codex>` in the repo root,",
              "or read this file and continue from the plan above.",
              f"Machine-readable copy: `handoff.json` (schema v{util.SCHEMA_VERSION}).",
              ""]
    return "\n".join(lines)


def snapshot(cwd: Path, goal=None, plan=None, decisions=None,
             open_questions=None, agent=None, transcript=None,
             auto=False, note=None) -> Path:
    root = util.git_root(cwd) or cwd
    base = root / util.CHECKPOINT_DIRNAME

    previous = None
    if auto:
        prev_dir = util.latest_checkpoint(cwd)
        if prev_dir is not None:
            previous = util.load_record(prev_dir)

    def _inherit(field, given):
        if given:
            return given
        if previous:
            return previous.get(field)
        return None

    goal = _inherit("goal", goal)
    plan = _inherit("plan", plan)
    decisions = _inherit("decisions", decisions)
    open_questions = _inherit("open_questions", open_questions)

    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    slug = _slug(goal or "task")
    checkpoint_id = f"{stamp}-{slug}"
    out_dir = base / checkpoint_id

    files = util.git_status_files(root)
    record = {
        "schema_version": util.SCHEMA_VERSION,
        "id": checkpoint_id,
        "created_at": now.isoformat().replace("+00:00", "Z"),
        "goal": goal,
        "plan": plan or [],
        "files_touched": files,
        "decisions": decisions or [],
        "open_questions": open_questions or [],
        "repo": {
            "root": str(root),
            "branch": _git_branch(root),
            "head": util.git_head_sha(root),
        },
        "agent": agent,
        "transcript": transcript,
        "note": note,
        "auto": bool(auto),
    }
    util.save_record(out_dir, record)
    (out_dir / "HANDOFF.md").write_text(
        render_handoff(record), encoding="utf-8")
    return out_dir
