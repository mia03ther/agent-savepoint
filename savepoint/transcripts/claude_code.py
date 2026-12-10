"""Importer for Claude Code session transcripts.

Location: `~/.claude/projects/<encoded cwd>/<session id>.jsonl` (or under
`$CLAUDE_CONFIG_DIR`). One JSON object per line; the lines this importer
reads are:

  {"type": "user", "message": {"role": "user", "content": str | [blocks]}}
  {"type": "assistant", "message": {"content": [text / tool_use blocks]}}
  {"type": "assistant", "isApiErrorMessage": true, "error": "rate_limit"}
  {"type": "system", "subtype": "compact_boundary"}

Every other line type (attachments, queue operations, cost state, ...)
is skipped, as is any line that is not valid JSON. Subagent lines
(`isSidechain`) only contribute file edits.
"""

from __future__ import annotations

import re
from pathlib import Path

from .. import util
from .common import (
    PROMPT_LIMIT,
    TEXT_LIMIT,
    add_file,
    classify_api_error,
    clean,
    iter_json_lines,
    new_session,
    todo,
)

EDIT_TOOLS = {
    "Edit": "file_path",
    "MultiEdit": "file_path",
    "Write": "file_path",
    "NotebookEdit": "notebook_path",
}
INTERRUPT_PREFIX = "[Request interrupted by user"
# User-role lines that are not things the user typed as a task.
NOT_A_PROMPT = (
    "<command-name>", "<command-message>", "<command-args>",
    "<local-command-stdout>", "<local-command-stderr>",
    "<bash-input>", "<bash-stdout>", "<bash-stderr>",
    "<system-reminder>", "<user-prompt-submit-hook>",
    "Caveat: The messages below were generated",
)
_TASK_ID_RE = re.compile(r"Task #?([\w-]+) created")


def _texts(content) -> list[str]:
    if isinstance(content, str):
        return [content] if content.strip() else []
    out = []
    if isinstance(content, list):
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text" \
                    and isinstance(block.get("text"), str) \
                    and block["text"].strip():
                out.append(block["text"])
    return out


def _result_text(block: dict) -> str:
    content = block.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(c.get("text", "")) for c in content
                         if isinstance(c, dict))
    return ""


def _task_id_from(tool_use_result) -> str | None:
    if isinstance(tool_use_result, dict):
        task = tool_use_result.get("task")
        if isinstance(task, dict) and task.get("id") is not None:
            return str(task["id"])
        for key in ("taskId", "id"):
            if tool_use_result.get(key) is not None:
                return str(tool_use_result[key])
    return None


def parse(path: Path, root: Path | None = None) -> dict:
    s = new_session("claude-code", path)
    stats = s["stats"]
    todo_list: list | None = None
    tasks: dict[str, dict] = {}
    pending_creates: dict[str, str] = {}   # tool_use id -> task subject
    pending_edits: dict[str, str] = {}     # tool_use id -> file path
    todo_seq = task_seq = -1
    boundaries = summaries = 0
    last: tuple | None = None
    seq = 0

    for obj in iter_json_lines(path, stats):
        seq += 1
        kind = obj.get("type")
        ts = obj.get("timestamp")
        if isinstance(ts, str):
            s["started_at"] = s["started_at"] or ts
            s["ended_at"] = ts
        if isinstance(obj.get("sessionId"), str) and not s["session_id"]:
            s["session_id"] = obj["sessionId"]
        if isinstance(obj.get("cwd"), str) and not s["cwd"]:
            s["cwd"] = obj["cwd"]
        if isinstance(obj.get("gitBranch"), str) and obj["gitBranch"]:
            s["git_branch"] = obj["gitBranch"]

        if kind == "system" and obj.get("subtype") == "compact_boundary":
            boundaries += 1
            continue
        msg = obj.get("message")
        if kind not in ("user", "assistant") or not isinstance(msg, dict):
            continue
        content = msg.get("content")
        sidechain = bool(obj.get("isSidechain"))

        if kind == "user":
            for block in content if isinstance(content, list) else []:
                if not isinstance(block, dict) or block.get("type") != "tool_result":
                    continue
                tid = block.get("tool_use_id")
                failed = bool(block.get("is_error"))
                if tid in pending_edits:
                    edited = pending_edits.pop(tid)
                    if not failed:
                        add_file(s, edited, root, s["cwd"])
                if tid in pending_creates:
                    subject = pending_creates.pop(tid)
                    m = _TASK_ID_RE.search(_result_text(block))
                    task_id = m.group(1) if m else _task_id_from(obj.get("toolUseResult"))
                    if task_id and not failed:
                        tasks[task_id] = {"text": subject, "status": "pending"}
                        task_seq = seq
                if not sidechain:
                    last = ("tool_result",)
            if sidechain or obj.get("isMeta"):
                continue
            if obj.get("isCompactSummary"):
                summaries += 1
                continue
            text = "\n".join(_texts(content)).strip()
            if not text:
                continue
            if text.startswith(INTERRUPT_PREFIX):
                last = ("interrupted",)
                continue
            if text.startswith(NOT_A_PROMPT):
                continue
            stats["user_prompts"] += 1
            if s["first_prompt"] is None:
                s["first_prompt"] = clean(text, PROMPT_LIMIT)
            s["last_prompt"] = clean(text, TEXT_LIMIT)
            last = ("prompt",)
            continue

        # assistant
        if obj.get("isApiErrorMessage"):
            if not sidechain:
                stats["api_errors"] += 1
                last = ("api_error", obj.get("error"),
                        " ".join(_texts(content)).strip())
            continue
        model = msg.get("model")
        if not sidechain and isinstance(model, str) and model \
                and not model.startswith("<"):
            s["model"] = model
        used_tool = False
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict) or block.get("type") != "tool_use":
                continue
            name = block.get("name")
            raw = block.get("input")
            args: dict = raw if isinstance(raw, dict) else {}
            tid = block.get("id")
            if name in EDIT_TOOLS:
                target = args.get(EDIT_TOOLS[name]) or args.get("path")
                if isinstance(target, str):
                    pending_edits[str(tid)] = target
            if sidechain:
                continue
            used_tool = True
            stats["tool_calls"] += 1
            if name == "TodoWrite" and isinstance(args.get("todos"), list):
                todo_list = [todo(t.get("content") or t.get("activeForm"),
                                  t.get("status"))
                             for t in args["todos"] if isinstance(t, dict)]
                todo_seq = seq
            elif name == "TaskCreate":
                new_task = args.get("subject") or args.get("description")
                if isinstance(new_task, str) and new_task.strip():
                    pending_creates[str(tid)] = new_task
            elif name == "TaskUpdate":
                task_id = str(args.get("taskId") or "")
                if task_id in tasks:
                    if args.get("status") == "deleted":
                        tasks.pop(task_id)
                    else:
                        status = util.normalize_status(args.get("status"))
                        if status:
                            tasks[task_id]["status"] = status
                        if isinstance(args.get("subject"), str) and args["subject"].strip():
                            tasks[task_id]["text"] = args["subject"]
                    task_seq = seq
        if sidechain:
            continue
        stats["assistant_messages"] += 1
        text = "\n".join(_texts(content)).strip()
        if text:
            s["last_agent_message"] = clean(text, TEXT_LIMIT)
        last = ("tool_use",) if used_tool else ("assistant",)

    # Tool calls whose result never made it into the transcript (the agent
    # was killed mid-tool): the edit may or may not have landed; list it.
    for edited in pending_edits.values():
        add_file(s, edited, root, s["cwd"])

    if tasks and task_seq > todo_seq:
        s["todos"] = [t for t in (todo(v["text"], v["status"])
                                  for v in tasks.values()) if t]
        s["todo_source"] = "TaskCreate/TaskUpdate"
    elif todo_list is not None:
        s["todos"] = [t for t in todo_list if t]
        s["todo_source"] = "TodoWrite"
    stats["compactions"] = boundaries or summaries

    if last is None:
        s["end_state"] = "unknown"
    elif last[0] == "assistant":
        s["end_state"] = "turn_complete"
    elif last[0] == "interrupted":
        s["end_state"] = "interrupted"
    elif last[0] == "api_error":
        code, text = last[1], last[2]
        s["end_state"] = classify_api_error(code, text)
        s["end_detail"] = clean(f"{code}: {text}" if code else text, 300)
    else:
        # a prompt, tool call or tool result with nothing after it: the
        # turn never finished (killed, crashed or the terminal closed)
        s["end_state"] = "incomplete"
    return s
