"""Render a savepoint record as the human/agent-readable HANDOFF.md."""

from __future__ import annotations

from . import util

MARK = {"completed": "[x]", "in_progress": "[~]", "pending": "[ ]"}

END_STATE_TEXT = {
    "turn_complete": "finished its last turn normally",
    "incomplete": "stopped mid-turn (killed, crashed or closed); "
                  "the last step may be half done",
    "interrupted": "was interrupted by the user",
    "rate_limited": "died on a rate / usage limit",
    "context_limit": "died because its context window was full",
    "api_error": "died on an API error",
    "unknown": "ended in an unknown state",
}


def _one_line(text: str) -> str:
    return " ".join(str(text).split())


def _gap_line(gap: dict) -> str:
    lo, hi = gap.get("from"), gap.get("to")
    span = f"step {lo}" if lo == hi else f"steps {lo}–{hi}"
    counts = gap.get("statuses") or {}
    parts = [f"{n} {k.replace('_', ' ')}" for k, n in counts.items() if n]
    detail = f" ({', '.join(parts)})" if parts else ""
    return f"   _… {span} omitted{detail}_"


def render_steps(steps: list[dict], total: int | None = None,
                 omitted: list | None = None) -> list[str]:
    """Numbered steps with [x]/[~]/[ ] marks.

    Compressed records keep each step's original number in `n`, and list
    dropped ranges in `omitted`, so gaps are shown instead of silently
    renumbering (which hid that steps were missing).
    """
    gaps = {g["from"]: g for g in omitted or []
            if isinstance(g, dict) and isinstance(g.get("from"), int)}
    lines: list[str] = []
    expected = 1
    for i, step in enumerate(steps):
        n = step.get("n") or (i + 1)
        if n > expected and expected in gaps:
            lines.append(_gap_line(gaps[expected]))
        mark = MARK.get(step.get("status") or "")
        lines.append(f"{n}. {mark + ' ' if mark else ''}{_one_line(step['text'])}")
        expected = n + 1
    if total is not None and expected <= total and expected in gaps:
        lines.append(_gap_line(gaps[expected]))
    return lines


def file_line(f: dict) -> str:
    sha = (f.get("sha256") or "")[:12]
    status = f.get("status", "?")
    if sha:
        tail = f" sha256:{sha}"
    elif "D" in status:
        tail = " (deleted)"
    else:
        tail = " (no content hash: missing or not a regular file)"
    return f"- `{f['path']}` ({status}){tail}"


def _quote(text: str) -> list[str]:
    return [f"> {line}" if line.strip() else ">" for line in text.splitlines()]


def _event_line(event: dict) -> str:
    name = event.get("name") or event.get("source") or "event"
    bits = []
    for key in ("error", "reason", "trigger"):
        if event.get(key):
            bits.append(str(event[key]))
    if event.get("exit_code") not in (None, ""):
        bits.append(f"exit code {event['exit_code']}")
    detail = event.get("detail")
    text = f"**Last event:** {name}"
    if bits:
        text += " — " + ", ".join(bits)
    if detail:
        text += f" ({_one_line(detail)})"
    return text


def render_handoff(record: dict) -> str:
    rec = util.normalize_record(record)
    session = rec.get("session") or {}
    repo = rec.get("repo") or {}
    raw_report = rec.get("compression")
    report: dict = raw_report if isinstance(raw_report, dict) else {}
    compact = bool(report)
    lines = ["# Handoff — resume this task", ""]
    if compact:
        omitted = report.get("omitted") or {}
        parts = [f"{n} {what[:-1] if n == 1 else what}"
                 for what, n in omitted.items() if n]
        lines += [
            f"> Compressed: ~{report.get('estimated_tokens')}/"
            f"{report.get('budget_tokens')} tokens, fidelity "
            f"{report.get('fidelity')}, extractive (no LLM)."
            + (f" Omitted: {', '.join(parts)}." if parts else "")
            + f" Full: `.savepoint/{rec.get('compressed_from')}/HANDOFF.md`",
            "",
        ]

    goal = rec.get("goal") or "(not set)"
    source = " _(taken from the first prompt of the transcript)_" \
        if rec.get("goal_source") == "transcript" else ""
    lines += [f"**Goal:** {goal}{source}", ""]
    lines.append(f"**Savepoint:** `{rec.get('id')}`  •  created "
                 f"{rec.get('created_at')}  •  agent: {rec.get('agent') or '-'}")
    if repo.get("head") or repo.get("branch"):
        where = f"branch `{repo['branch']}`" if repo.get("branch") else "detached HEAD"
        line = f"**Repo:** {where}"
        if repo.get("head"):
            line += f" at `{repo['head'][:12]}`"
        if repo.get("base") and repo.get("base") != repo.get("head"):
            line += f"; task base `{repo['base'][:12]}`"
        lines.append(line)
    event = rec.get("event") or {}
    if any(event.get(k) not in (None, "") for k in ("name", "error", "exit_code")):
        lines.append(_event_line(event))
    if rec.get("note"):
        lines.append(f"**Note:** {_one_line(rec['note'])}")
    if session.get("end_state"):
        sid = (session.get("session_id") or "")[:8]
        state = END_STATE_TEXT.get(session["end_state"], session["end_state"])
        line = f"**Previous session:** {session.get('format') or 'agent'}"
        line += f" `{sid}`" if sid else ""
        line += f" {state}"
        if session.get("end_detail"):
            line += f": {_one_line(session['end_detail'])}"
        lines.append(line)

    plan = rec.get("plan") or []
    lines += ["", "## Plan", ""]
    if plan or rec.get("plan_omitted"):
        if any(s.get("status") for s in plan):
            lines += ["_[x] done · [~] in progress · [ ] pending_", ""]
        lines += render_steps(plan, rec.get("plan_total"), rec.get("plan_omitted"))
    else:
        lines.append("(no plan recorded)")

    todos = session.get("todos") or []
    if (todos or session.get("todos_omitted")) \
            and rec.get("plan_source") != "transcript" \
            and (session.get("todos_total") or not util.same_steps(todos, plan)):
        lines += ["", "## Agent todo list (from the transcript)", ""]
        lines += render_steps(todos, session.get("todos_total"),
                              session.get("todos_omitted"))

    files = rec.get("files_touched") or []
    lines += ["", "## Files touched", ""]
    uncommitted = [f for f in files if f.get("state") != "committed"]
    committed = [f for f in files if f.get("state") == "committed"]
    if uncommitted:
        lines.append("Uncommitted (work in progress):")
        lines += [file_line(f) for f in uncommitted]
    if committed:
        if uncommitted:
            lines.append("")
        base = (repo.get("base") or "")[:12]
        lines.append(f"Committed since the task base{f' `{base}`' if base else ''}:")
        lines += [file_line(f) for f in committed]
    omitted_files = rec.get("files_omitted")
    if omitted_files:
        more = "more " if files else ""
        lines.append(f"   _… {omitted_files} {more}file(s) omitted_")
    elif not files:
        lines.append("(no files touched according to git)")
    known = {f["path"] for f in files}
    extra = [p for p in session.get("files_edited") or [] if p not in known]
    if extra:
        lines += ["", ("Also edited according to the transcript "
                       "(no change versus git now, or outside the repo):")]
        lines += [f"- `{p}`" for p in extra]

    lines += ["", "## Decisions", ""]
    lines += [f"- {_one_line(d)}" for d in rec["decisions"]] or ["(none recorded)"]
    lines += ["", "## Open questions", ""]
    lines += [f"- {_one_line(q)}" for q in rec["open_questions"]] or ["(none recorded)"]

    exchange = []
    first = session.get("first_prompt")
    if first and rec.get("goal_source") != "transcript" \
            and first != session.get("last_prompt"):
        exchange += ["**First user prompt (the original request):**", ""] + _quote(first) + [""]
    if session.get("last_prompt"):
        exchange += ["**Last user prompt:**", ""] + _quote(session["last_prompt"]) + [""]
    if session.get("last_agent_message"):
        exchange += ["**Last agent message:**", ""] + _quote(session["last_agent_message"]) + [""]
    if exchange:
        lines += ["", "## From the transcript", ""] + exchange[:-1]

    if compact:
        lines += ["", "## Resume", "",
                  ("Run `savepoint verify`, then continue from the first "
                   "step not marked [x]."), ""]
        return "\n".join(lines)
    lines += [
        "", "## Resume", "",
        ("1. Run `savepoint verify` (or diff the files above yourself) to "
         "check the savepoint still matches the repo."),
        ("2. Continue from the first step that is not [x]; do not redo "
         "completed work."),
        f"3. Machine-readable copy: `handoff.json` (schema v{util.SCHEMA_VERSION}).",
        "",
    ]
    return "\n".join(lines)
