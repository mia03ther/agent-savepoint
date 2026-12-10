"""`savepoint compress`: fixed-budget extractive compression, no LLM.

Nothing is rewritten or summarised: every item is either kept verbatim,
cut (long free text, with a "[+N chars]" marker), or dropped and listed
in the report.

Priority (kept first, dropped last):
  1. goal, decisions, open questions - always kept in full
  2. how the last session ended (rate limit, crash, ...) - a few tokens
  3. plan steps - see below
  4. uncommitted files - path + status + sha256 cut to 12 chars
  5. the agent's last message
  6. the agent's own todo list, when it differs from the plan
  7. files committed since the task base
  8. last user prompt, repo line, note, first prompt
  Always dropped: transcript path, repo root, session statistics.

Plan steps: if no step has a status, steps are kept as a strict prefix
(the first N steps, then everything after the first one that does not
fit is cut). If statuses are known, the step in progress and the pending
steps are kept first, then the most recent completed ones; dropped
ranges are shown in place ("steps 2-9 omitted (8 completed)") instead of
renumbering what is left.

The budget is measured on the rendered `HANDOFF.compressed.md` - the
text the next agent actually reads - with a CJK-aware token estimate.
Fidelity = characters of content kept / characters of content in the
original (goal, decisions, questions, steps, file paths, transcript
text, note); metadata such as hashes and timestamps is not counted.
"""

from __future__ import annotations

import sys
from pathlib import Path

from . import util
from .render import file_line, render_handoff, render_steps

MIN_CLIP = 80      # never keep a stub shorter than this many characters
EXACT_LIMIT = 400  # above this many candidate items, select by estimate

_TEXT_LABELS = {
    "last_agent_message": "last agent message",
    "last_prompt": "last user prompt",
    "first_prompt": "first user prompt",
    "note": "note",
}


def _step_order(steps: list[dict]) -> list[int]:
    if not any(s.get("status") for s in steps):
        return list(range(len(steps)))
    doing = [i for i, s in enumerate(steps) if s.get("status") == "in_progress"]
    pending = [i for i, s in enumerate(steps) if s.get("status") in ("pending", None)]
    done = [i for i, s in enumerate(steps) if s.get("status") == "completed"]
    return doing + pending + done[::-1]


def _gaps(steps: list[dict], kept: set[int]) -> list[dict]:
    gaps: list[dict] = []
    for i, step in enumerate(steps):
        if i in kept:
            continue
        status = step.get("status") or "unknown status"
        if gaps and gaps[-1]["to"] == i:      # extends the previous run
            gap = gaps[-1]
            gap["to"] = i + 1
        else:
            gap = {"from": i + 1, "to": i + 1, "statuses": {}}
            gaps.append(gap)
        gap["statuses"][status] = gap["statuses"].get(status, 0) + 1
    return gaps


def _tokens(text: str) -> int:
    return util.estimate_tokens(text)


class _Unit:
    __slots__ = ("content", "cost", "group", "key", "kind", "label", "text")

    def __init__(self, kind, key, group, cost, content, label, text=None):
        self.kind, self.key, self.group = kind, key, group
        self.cost, self.content, self.label, self.text = cost, content, label, text


def compress_record(record: dict, budget_tokens: int = 2000,
                    budget: int | None = None) -> tuple[dict, dict]:
    """Return (compressed_record, report). Pure function, no I/O."""
    if budget is not None:
        budget_tokens = budget
    rec = util.normalize_record(record)
    session = rec.get("session") or {}
    plan = rec["plan"]
    todos = session.get("todos") or []
    separate_todos = bool(todos) and rec.get("plan_source") != "transcript" \
        and not util.same_steps(todos, plan)
    files = rec["files_touched"]
    known = {f["path"] for f in files}
    extra_files = [p for p in session.get("files_edited") or [] if p not in known]

    units: list[_Unit] = []
    if session.get("end_state") or rec.get("event"):
        units.append(_Unit("status", None, None, 40, 0, "how the last session ended"))
    for i in _step_order(plan):
        line = render_steps([dict(plan[i], n=i + 1)])[0]
        units.append(_Unit("plan", i, "plan", _tokens(line) + 1, len(plan[i]["text"]),
                           f"plan step {i + 1} ({plan[i].get('status') or 'status unknown'}): "
                           f"{util.clip(plan[i]['text'], 80)}"))
    file_units: dict[str, list[_Unit]] = {"uncommitted": [], "committed": []}
    for i, f in enumerate(files):
        state = "committed" if f.get("state") == "committed" else "uncommitted"
        cost = _tokens(file_line(dict(f, sha256=(f.get("sha256") or "")[:12] or None))) + 1
        file_units[state].append(_Unit("file", i, state, cost, len(f["path"]),
                                       f"file ({state}): {f['path']}"))
    units += file_units["uncommitted"]

    def text_unit(key):
        text = session.get(key) if key != "note" else rec.get("note")
        if text:
            units.append(_Unit("text", key, None, _tokens(text) + 8, len(text),
                               _TEXT_LABELS[key], text))

    text_unit("last_agent_message")
    if separate_todos:
        for i in _step_order(todos):
            line = render_steps([dict(todos[i], n=i + 1)])[0]
            units.append(_Unit("todo", i, "todo", _tokens(line) + 1, len(todos[i]["text"]),
                               f"agent todo {i + 1} ({todos[i].get('status')}): "
                               f"{util.clip(todos[i]['text'], 80)}"))
    units += file_units["committed"]
    text_unit("last_prompt")
    if rec["repo"].get("head") or rec["repo"].get("branch"):
        units.append(_Unit("repo", None, None, 30, 0, "repo branch / HEAD line"))
    text_unit("note")
    for i, p in enumerate(extra_files):
        units.append(_Unit("extra", i, "extra", _tokens(p) + 4, len(p),
                           f"file edited per transcript: {p}"))
    if rec.get("goal_source") != "transcript":
        text_unit("first_prompt")

    def omitted_counts(selected: dict) -> dict:
        counts = {"plan steps": 0, "todo items": 0, "files": 0, "transcript texts": 0}
        for unit in units:
            key = {"plan": "plan steps", "todo": "todo items", "file": "files",
                   "extra": "files", "text": "transcript texts"}.get(unit.kind)
            if key and unit not in selected:
                counts[key] += 1
        return {k: v for k, v in counts.items() if v}

    def build(selected: dict) -> dict:
        """selected: unit -> kept text length (None = whole unit)."""
        kinds: dict[str, set] = {}
        texts: dict[str, str | None] = {}
        for unit, keep in selected.items():
            kinds.setdefault(unit.kind, set()).add(unit.key)
            if unit.kind == "text":
                texts[unit.key] = unit.text if keep is None else util.clip(unit.text, keep)
        kept_plan = kinds.get("plan", set())
        out = {
            "schema_version": util.SCHEMA_VERSION,
            "id": rec.get("id"),
            "created_at": rec.get("created_at"),
            "goal": rec.get("goal"),
            "goal_source": rec.get("goal_source"),
            "plan": [dict(plan[i], n=i + 1) for i in sorted(kept_plan)],
            "plan_source": rec.get("plan_source"),
            "plan_total": len(plan),
            "plan_omitted": _gaps(plan, kept_plan),
            "files_touched": [dict(files[i], sha256=(files[i].get("sha256") or "")[:12] or None)
                              for i in sorted(kinds.get("file", set()))],
            "files_omitted": len(files) - len(kinds.get("file", set())),
            "decisions": list(rec["decisions"]),
            "open_questions": list(rec["open_questions"]),
            "repo": ({k: rec["repo"].get(k) for k in ("branch", "head", "base")}
                     if "repo" in kinds else {}),
            "agent": rec.get("agent"),
            "note": texts.get("note"),
            "event": rec.get("event") if "status" in kinds else None,
            "session": None,
            "compressed_from": rec.get("id"),
            "budget_tokens": budget_tokens,
            "method": "extractive, no LLM call",
            # Placeholder for the report header, with the real omitted
            # counts and the widest possible numbers, so the header line is
            # paid for while choosing what fits.
            "compression": {"estimated_tokens": budget_tokens,
                            "budget_tokens": budget_tokens, "fidelity": 0.999,
                            "omitted": omitted_counts(selected)},
        }
        if session:
            kept_todos = kinds.get("todo", set())
            status = "status" in kinds
            out["session"] = {
                "format": session.get("format"),
                "session_id": session.get("session_id"),
                "end_state": session.get("end_state") if status else None,
                "end_detail": session.get("end_detail") if status else None,
                "last_agent_message": texts.get("last_agent_message"),
                "last_prompt": texts.get("last_prompt"),
                "first_prompt": texts.get("first_prompt"),
                "todos": [dict(todos[i], n=i + 1) for i in sorted(kept_todos)]
                if separate_todos else [],
                "todos_total": len(todos) if separate_todos else 0,
                "todos_omitted": _gaps(todos, kept_todos) if separate_todos else [],
                "files_edited": [extra_files[i] for i in sorted(kinds.get("extra", set()))],
            }
        return out

    def measure(selected: dict) -> int:
        return _tokens(render_handoff(build(selected)))

    selected: dict[_Unit, int | None] = {}
    blocked: set[str] = set()
    everything: dict[_Unit, int | None] = {u: None for u in units}
    if measure(everything) <= budget_tokens:
        selected = everything      # it all fits: nothing to cut
    total = measure(selected)
    if selected or total >= budget_tokens:
        pass
    elif len(units) <= EXACT_LIMIT:
        # Exact greedy: every candidate is measured on the real render, so
        # one-off structure (status legend, "omitted" lines, group labels)
        # is paid for exactly. Cheap at normal savepoint sizes.
        for unit in units:
            if unit.group in blocked:
                continue
            trial = {**selected, unit: None}
            cost = measure(trial)
            if cost <= budget_tokens:
                selected, total = trial, cost
                continue
            if unit.kind == "text":
                keep = _fit_clip(unit, selected, measure, budget_tokens)
                if keep >= MIN_CLIP:
                    selected = {**selected, unit: keep}
                    total = measure(selected)
                    continue
            if unit.group in ("plan", "todo"):
                blocked.add(unit.group)   # keep plans a prefix of the priority order
    else:
        # Very large savepoints: estimated costs, then the exact trim below.
        remaining = budget_tokens - total
        for unit in units:
            if unit.group in blocked:
                continue
            if unit.cost <= remaining:
                selected[unit] = None
                remaining -= unit.cost
            elif unit.group in ("plan", "todo"):
                blocked.add(unit.group)
        total = measure(selected)
    order = [u for u in units if u in selected]
    while total > budget_tokens and order:
        excess = total - budget_tokens
        freed = 0
        while order and freed < excess:
            unit = order.pop()
            selected.pop(unit)
            freed += unit.cost
        total = measure(selected)

    compressed = build(selected)
    dropped = []
    for unit in units:
        if unit not in selected:
            dropped.append(f"{unit.label} dropped" if unit.kind in ("text", "status", "repo")
                           else unit.label)
            continue
        cut_to = selected[unit]
        if cut_to is not None:
            dropped.append(f"{unit.label} cut to {cut_to} of {len(unit.text)} chars")
    context = [name for name, present in (
        ("transcript path", rec.get("transcript")),
        ("repo root", rec["repo"].get("root")),
        ("session statistics", session.get("stats")),
    ) if present]
    if context:
        dropped.append("context dropped: " + ", ".join(context))
    if total > budget_tokens:
        dropped.append("budget smaller than the mandatory core (goal / decisions / "
                       "open questions); the output still exceeds the budget")

    core_content = len(rec.get("goal") or "") \
        + sum(len(d) for d in rec["decisions"]) + sum(len(q) for q in rec["open_questions"])
    total_content = core_content + sum(u.content for u in units)
    kept_content = core_content + sum(
        u.content if keep is None else min(keep, u.content)
        for u, keep in selected.items())
    report = {
        "budget_tokens": budget_tokens,
        "estimated_tokens": total,
        "fits": total <= budget_tokens,
        "fidelity": round(kept_content / total_content, 3) if total_content else 1.0,
        "kept_chars": kept_content,
        "total_chars": total_content,
        "omitted": omitted_counts(selected),
        "dropped": dropped,
        "method": "extractive (keep / cut / drop), no LLM call",
    }
    compressed["compression"] = report
    # The report itself is rendered at the top of the file; re-measure.
    report["estimated_tokens"] = _tokens(render_handoff(compressed))
    report["fits"] = report["estimated_tokens"] <= budget_tokens
    return compressed, report


def _fit_clip(unit: _Unit, selected: dict, measure, budget: int) -> int:
    """Longest prefix of a text unit that still fits, measured exactly."""
    lo, hi = 0, len(unit.text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if measure({**selected, unit: mid}) <= budget:
            lo = mid
        else:
            hi = mid - 1
    return lo


def compress(cwd: Path, savepoint_dir: Path | None, budget: int) -> int:
    if savepoint_dir is None:
        savepoint_dir = util.latest_savepoint(cwd)
    if savepoint_dir is None or not (savepoint_dir / "handoff.json").is_file():
        print("no savepoint found under .savepoint/", file=sys.stderr)
        return 2
    try:
        record = util.load_record(savepoint_dir)
    except (OSError, ValueError) as e:
        print(f"cannot read savepoint: {e}", file=sys.stderr)
        return 2
    compressed, report = compress_record(record, budget)
    # Write compressed siblings without touching the original.
    util.write_text_atomic(savepoint_dir / "handoff.compressed.json",
                           util.dump_json(compressed))
    util.write_text_atomic(savepoint_dir / "HANDOFF.compressed.md",
                           render_handoff(compressed))
    print(f"savepoint: {record.get('id')}")
    print(f"budget: {budget} tokens; compressed to ~{report['estimated_tokens']} "
          f"tokens; fidelity {report['fidelity']} "
          f"({report['kept_chars']}/{report['total_chars']} content chars kept)")
    for d in report["dropped"]:
        print(f"  dropped: {d}")
    if not report["dropped"]:
        print("  dropped: nothing")
    if not report["fits"]:
        print("warning: the mandatory core does not fit in this budget",
              file=sys.stderr)
    print(f"  {savepoint_dir / 'HANDOFF.compressed.md'}")
    return 0
