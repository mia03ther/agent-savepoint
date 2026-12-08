"""`checkpoint compress`: fixed-budget extractive compression, no LLM.

Priority (kept first, dropped last):
  1. goal, decisions, open questions — always kept in full
  2. plan steps — kept in order until the budget runs out
  3. files touched — paths kept, sha256 truncated to 12 chars
  4. everything else (repo context, notes) — dropped first

Reports exactly what was dropped and a fidelity score
(kept_chars / total_chars). Output: `handoff.compressed.json` and
`HANDOFF.compressed.md` next to the original checkpoint.
"""

from __future__ import annotations

import sys
from pathlib import Path

from . import util
from .snapshot import render_handoff


def compress_record(record: dict, budget_tokens: int = 2000, budget: int | None = None) -> tuple[dict, dict]:
    """Return (compressed_record, report). Pure function, no I/O."""
    if budget is not None:
        budget_tokens = budget
    total_chars = len(str(record))
    budget_chars = budget_tokens * 4

    compressed = {
        "schema_version": record.get("schema_version", util.SCHEMA_VERSION),
        "id": record.get("id"),
        "created_at": record.get("created_at"),
        "goal": record.get("goal"),
        "decisions": list(record.get("decisions") or []),
        "open_questions": list(record.get("open_questions") or []),
        "plan": [],
        "files_touched": [],
        "compressed_from": record.get("id"),
        "budget_tokens": budget_tokens,
        "method": "extractive, no LLM call",
    }
    dropped: list[str] = []
    for key in ("repo", "agent", "transcript", "note"):
        if record.get(key):
            dropped.append(f"context field dropped: {key}")

    def _chars(r: dict) -> int:
        return len(str(r))

    # Files: paths only, short sha.
    for f in record.get("files_touched") or []:
        compressed["files_touched"].append({
            "path": f["path"],
            "status": f.get("status", "?"),
            "sha256": (f.get("sha256") or "")[:12],
        })

    # Plan: add steps in order while they fit.
    for step in record.get("plan") or []:
        trial = dict(compressed)
        trial["plan"] = compressed["plan"] + [step]
        if _chars(trial) <= budget_chars:
            compressed["plan"].append(step)
        else:
            dropped.append(f"plan step dropped: {step[:80]}")

    if _chars(compressed) > budget_chars:
        # Budget smaller than the mandatory core: trim file entries.
        while compressed["files_touched"] and _chars(compressed) > budget_chars:
            dropped.append(
                "file entry dropped: "
                f"{compressed['files_touched'].pop()['path']}")
        if _chars(compressed) > budget_chars:
            dropped.append(
                "budget smaller than mandatory core (goal/decisions/questions); "
                "compressed output still exceeds budget")

    kept_chars = _chars(compressed)
    report = {
        "budget_tokens": budget_tokens,
        "estimated_tokens": util.estimate_tokens(str(compressed)),
        "fidelity": round(kept_chars / max(total_chars, 1), 3),
        "dropped": dropped,
    }
    compressed["compression"] = report
    return compressed, report


def compress(cwd: Path, checkpoint_dir: Path | None, budget: int) -> int:
    if checkpoint_dir is None:
        checkpoint_dir = util.latest_checkpoint(cwd)
    if checkpoint_dir is None or not (checkpoint_dir / "handoff.json").is_file():
        print("no checkpoint found under .checkpoint/", file=sys.stderr)
        return 2
    record = util.load_record(checkpoint_dir)
    compressed, report = compress_record(record, budget)
    # Write compressed siblings without touching the original.
    import json
    with open(checkpoint_dir / "handoff.compressed.json", "w",
              encoding="utf-8") as f:
        json.dump(compressed, f, ensure_ascii=False, indent=2)
        f.write("\n")
    (checkpoint_dir / "HANDOFF.compressed.md").write_text(
        render_handoff(compressed), encoding="utf-8")
    print(f"checkpoint: {record.get('id')}")
    print(f"budget: {budget} tokens (~{budget * 4} chars); "
          f"compressed to ~{report['estimated_tokens']} tokens; "
          f"fidelity {report['fidelity']}")
    for d in report["dropped"]:
        print(f"  dropped: {d}")
    if not report["dropped"]:
        print("  dropped: nothing")
    return 0
