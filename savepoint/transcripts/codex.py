"""Importer for Codex CLI rollout files.

Location: `~/.codex/sessions/YYYY/MM/DD/rollout-<time>-<id>.jsonl` (or
under `$CODEX_HOME`). Current files wrap every line in an envelope:

  {"timestamp": ..., "type": "session_meta" | "turn_context" |
   "response_item" | "event_msg" | "compacted", "payload": {...}}

Older files have a bare session-meta first line followed by bare
response items; the oldest TypeScript-era files are one JSON document
with `"session"` and `"items"`. All three are read. Unknown line types
and invalid lines are skipped, never fatal.
"""

from __future__ import annotations

import json
from pathlib import Path

from .common import (
    PROMPT_LIMIT,
    TEXT_LIMIT,
    add_file,
    classify_api_error,
    clean,
    iter_json_lines,
    new_session,
    patch_paths,
    todo,
)

ENVELOPE_TYPES = {"session_meta", "turn_context", "response_item",
                  "event_msg", "compacted", "session_state"}
RESPONSE_TYPES = {"message", "function_call", "function_call_output",
                  "custom_tool_call", "custom_tool_call_output",
                  "local_shell_call", "reasoning", "web_search_call"}
# User-role messages Codex injects itself (environment, AGENTS.md, ...).
NOT_A_PROMPT = ("<environment_context", "<user_instructions", "<permissions",
                "<developer", "<turn_aborted", "<user_shell_command",
                "<INSTRUCTIONS", "# AGENTS.md instructions", "<subagent",
                "<skill")


def _records(path: Path, stats: dict):
    """Yield (kind, payload, timestamp) for every readable line."""
    if path.suffix == ".json":
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                doc = json.load(f)
        except ValueError:
            doc = None
        if isinstance(doc, dict) and isinstance(doc.get("items"), list):
            raw = doc.get("session")
            meta = raw if isinstance(raw, dict) else {}
            yield "session_meta", meta, meta.get("timestamp")
            for item in doc["items"]:
                if isinstance(item, dict):
                    yield "response_item", item, None
            return
    for i, obj in enumerate(iter_json_lines(path, stats)):
        kind = obj.get("type")
        payload = obj.get("payload")
        if kind in ENVELOPE_TYPES and isinstance(payload, dict):
            yield kind, payload, obj.get("timestamp")
        elif i == 0 and kind is None and ("instructions" in obj or "id" in obj):
            yield "session_meta", obj, obj.get("timestamp")
        elif kind in RESPONSE_TYPES:
            yield "response_item", obj, obj.get("timestamp")


def _content_text(content) -> str:
    if isinstance(content, str):
        return content
    parts = []
    for c in content if isinstance(content, list) else []:
        if isinstance(c, dict) and isinstance(c.get("text"), str):
            parts.append(c["text"])
    return "\n".join(parts)


def _is_prompt(text) -> bool:
    return isinstance(text, str) and bool(text.strip()) \
        and not text.lstrip().startswith(NOT_A_PROMPT)


def _args(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            value = json.loads(raw)
        except ValueError:
            return {}
        return value if isinstance(value, dict) else {}
    return {}


def _plan(args: dict) -> list[dict] | None:
    items = args.get("plan")
    if not isinstance(items, list):
        return None
    return [t for t in (todo(x.get("step"), x.get("status"))
                        for x in items if isinstance(x, dict)) if t]


def _change_targets(path: str, change) -> list[str]:
    out = [path]
    if isinstance(change, dict):
        # {"type": "update", "move_path": ...} or {"update": {...}}
        for value in [change, *change.values()]:
            if isinstance(value, dict) and isinstance(value.get("move_path"), str):
                out.append(value["move_path"])
    return out


def _exhausted_window(rate_limits) -> str | None:
    if not isinstance(rate_limits, dict):
        return None
    for name in ("primary", "secondary"):
        window = rate_limits.get(name)
        if isinstance(window, dict):
            used = window.get("used_percent")
            if isinstance(used, (int, float)) and used >= 100:
                minutes = window.get("window_minutes")
                span = f"{minutes}-minute " if minutes else ""
                return f"usage limit reached ({name} {span}window at {used:g}%)"
    return None


def parse(path: Path, root: Path | None = None) -> dict:
    s = new_session("codex", path)
    stats = s["stats"]
    event_prompts: list[str] = []
    item_prompts: list[str] = []
    plan: list[dict] | None = None
    compacted_items = compacted_events = 0
    limit_hit: str | None = None
    last: tuple | None = None

    for kind, p, ts in _records(path, stats):
        if isinstance(ts, str):
            s["started_at"] = s["started_at"] or ts
            s["ended_at"] = ts
        if kind == "session_meta":
            s["session_id"] = s["session_id"] or p.get("id")
            s["cwd"] = s["cwd"] or p.get("cwd")
            git = p.get("git") if isinstance(p.get("git"), dict) else {}
            s["git_commit"] = s["git_commit"] or git.get("commit_hash")
            s["git_branch"] = s["git_branch"] or git.get("branch")
            if isinstance(p.get("timestamp"), str) and not s["started_at"]:
                s["started_at"] = p["timestamp"]
        elif kind == "turn_context":
            if isinstance(p.get("model"), str):
                s["model"] = p["model"]
            s["cwd"] = s["cwd"] or p.get("cwd")
        elif kind == "compacted":
            compacted_items += 1
        elif kind == "event_msg":
            et = p.get("type")
            if et == "user_message":
                if _is_prompt(p.get("message")):
                    event_prompts.append(p["message"])
                    last = ("prompt",)
            elif et == "agent_message":
                if isinstance(p.get("message"), str) and p["message"].strip():
                    s["last_agent_message"] = clean(p["message"], TEXT_LIMIT)
                    last = ("assistant",)
            elif et == "task_started":
                last = ("started",)
            elif et == "task_complete":
                if isinstance(p.get("last_agent_message"), str) \
                        and p["last_agent_message"].strip():
                    s["last_agent_message"] = clean(p["last_agent_message"],
                                                    TEXT_LIMIT)
                last = ("complete",)
            elif et == "turn_aborted":
                last = ("interrupted", p.get("reason"))
            elif et == "error":
                stats["api_errors"] += 1
                last = ("error", json.dumps(p.get("codex_error_info")),
                        p.get("message"))
            elif et == "stream_error":
                stats["api_errors"] += 1  # a retry notice, not fatal by itself
            elif et == "token_count":
                limit_hit = _exhausted_window(p.get("rate_limits"))
            elif et == "context_compacted":
                compacted_events += 1
            elif et == "plan_update":
                plan = _plan(p) or plan
            elif et == "patch_apply_end" and p.get("success", True):
                changes = p.get("changes")
                for target, change in (changes.items() if isinstance(changes, dict) else []):
                    for f in _change_targets(target, change):
                        add_file(s, f, root, s["cwd"])
        elif kind == "response_item":
            it = p.get("type")
            if it == "message":
                text = _content_text(p.get("content"))
                if p.get("role") == "user":
                    if _is_prompt(text):
                        item_prompts.append(text)
                        last = ("prompt",)
                elif p.get("role") == "assistant" and text.strip():
                    stats["assistant_messages"] += 1
                    s["last_agent_message"] = clean(text, TEXT_LIMIT)
                    last = ("assistant",)
            elif it in ("function_call", "custom_tool_call", "local_shell_call"):
                stats["tool_calls"] += 1
                last = ("tool",)
                name = p.get("name") or ""
                args = _args(p.get("arguments"))
                if name == "update_plan":
                    plan = _plan(args) or plan
                    continue
                patch = None
                if name == "apply_patch":
                    patch = args.get("input") or p.get("input")
                else:
                    command = args.get("command") or args.get("cmd")
                    if command is None and isinstance(p.get("action"), dict):
                        command = p["action"].get("command")
                    if isinstance(command, list):
                        command = "\n".join(str(c) for c in command)
                    patch = command if isinstance(command, str) else p.get("input")
                for f in patch_paths(patch if isinstance(patch, str) else ""):
                    add_file(s, f, root, s["cwd"])
            elif it in ("function_call_output", "custom_tool_call_output"):
                last = ("tool_result",)

    prompts = event_prompts or item_prompts
    stats["user_prompts"] = len(prompts)
    if prompts:
        s["first_prompt"] = clean(prompts[0], PROMPT_LIMIT)
        s["last_prompt"] = clean(prompts[-1], TEXT_LIMIT)
    if plan is not None:
        s["todos"] = plan
        s["todo_source"] = "update_plan"
    stats["compactions"] = compacted_items or compacted_events

    last = last or (None,)
    state = last[0]
    if state == "error":
        s["end_state"] = classify_api_error(last[1], last[2])
        s["end_detail"] = clean(str(last[2] or last[1]), 300)
    elif state == "interrupted":
        s["end_state"] = "interrupted"
        s["end_detail"] = clean(str(last[1]), 100) if last[1] else None
    elif limit_hit and state != "complete":
        s["end_state"] = "rate_limited"
        s["end_detail"] = limit_hit
    elif state in ("complete", "assistant"):
        s["end_state"] = "turn_complete"
        if limit_hit:
            s["end_detail"] = limit_hit + " — the next turn will fail"
    elif state is None:
        s["end_state"] = "unknown"
    else:
        s["end_state"] = "incomplete"
    return s
