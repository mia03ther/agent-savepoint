"""Helpers shared by the native transcript importers.

Everything here is extraction: text is cut, never rewritten. Free text
taken from a transcript is clipped and passed through a best-effort
secret scrubber before it lands in a savepoint, because savepoints are
meant to be committed.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path, PurePath

from .. import util

TEXT_LIMIT = 600          # last prompt / last agent message
PROMPT_LIMIT = 1200       # first prompt (often the task statement)
TODO_LIMIT = 300          # one todo / plan step

# Session end states, in plain words:
#   turn_complete  the agent finished its last turn normally
#   incomplete     the transcript stops mid-turn (killed, crashed, closed)
#   interrupted    the user interrupted the agent
#   rate_limited   the last turn died on a rate / usage limit (429)
#   context_limit  the last turn died because the context was full
#   api_error      the last turn died on another API error
#   unknown        nothing usable in the transcript
END_STATES = ("turn_complete", "incomplete", "interrupted", "rate_limited",
              "context_limit", "api_error", "unknown")

_SECRET_PATTERNS = [
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----", re.DOTALL),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{30,}"),
    re.compile(r"\bglpat-[A-Za-z0-9_\-]{20,}"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/\-]{20,}=*"),
]


def redact(text: str) -> str:
    """Best-effort removal of obvious credentials (API keys, tokens)."""
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub("[redacted]", text)
    return text


def clean(text, limit: int = TEXT_LIMIT) -> str | None:
    if not isinstance(text, str) or not text.strip():
        return None
    return util.clip(redact(text), limit)


def new_session(fmt: str, path: Path) -> dict:
    return {
        "format": fmt,
        "path": str(path),
        "session_id": None,
        "cwd": None,
        "git_branch": None,
        "git_commit": None,
        "model": None,
        "started_at": None,
        "ended_at": None,
        "first_prompt": None,
        "last_prompt": None,
        "last_agent_message": None,
        "todos": [],
        "todo_source": None,
        "files_edited": [],
        "end_state": "unknown",
        "end_detail": None,
        "stats": {
            "user_prompts": 0,
            "assistant_messages": 0,
            "tool_calls": 0,
            "api_errors": 0,
            "compactions": 0,
            "invalid_lines": 0,
        },
    }


def classify_api_error(code, text) -> str:
    """Map an API error code / message to an end state."""
    s = f"{code or ''} {text or ''}".lower()
    if code == "rate_limit" or any(k in s for k in (
            "rate limit", "rate_limit", "ratelimit", "429", "usage limit",
            "usage_limit", "too many requests", "quota")):
        return "rate_limited"
    if any(k in s for k in (
            "prompt is too long", "context window", "context_window",
            "context length", "context_length", "maximum context",
            "too many tokens")):
        return "context_limit"
    return "api_error"


def iter_json_lines(path: Path, stats: dict | None = None):
    """Yield one dict per JSONL line; skip blank or corrupt lines.

    A transcript cut off mid-write (the agent was killed) usually ends in
    a partial line; that line is counted and skipped, never fatal.
    """
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                if stats is not None:
                    stats["invalid_lines"] = stats.get("invalid_lines", 0) + 1
                continue
            if isinstance(obj, dict):
                yield obj


def _norm(p: str) -> str:
    return os.path.normcase(os.path.normpath(p))


def _resolve(p: Path) -> Path:
    try:
        return p.resolve()
    except OSError:
        return p


def rel_path(path: str, root: Path | None, cwd: str | None = None) -> str:
    """Express a path from a transcript relative to the repo root.

    Agents log absolute paths (Claude Code) or paths relative to the
    session cwd (Codex patches). Paths outside the repo stay absolute.
    """
    raw = str(path)
    p = PurePath(raw)
    if not (p.is_absolute() or raw.startswith(("/", "\\"))):
        if not cwd:
            return PurePath(os.path.normpath(raw)).as_posix()
        p = PurePath(cwd) / p
    if root is None:
        return PurePath(os.path.normpath(p)).as_posix()
    candidates = [(os.path.normpath(p), os.path.normpath(root))]
    candidates.append((str(_resolve(Path(p))), str(_resolve(Path(root)))))
    for child, parent in candidates:
        try:
            rel = PurePath(child).relative_to(PurePath(parent))
        except ValueError:
            # case-insensitive file systems (macOS default, Windows)
            if _norm(child).startswith(_norm(parent) + os.sep.lower()):
                rel = PurePath(child[len(parent) + 1:])
            else:
                continue
        return rel.as_posix() or "."
    return PurePath(os.path.normpath(p)).as_posix()


def is_within(child: str | None, root: Path) -> bool:
    if not child:
        return False
    for c, r in ((_norm(child), _norm(str(root))),
                 (_norm(str(_resolve(Path(child)))),
                  _norm(str(_resolve(root))))):
        if c == r or c.startswith(r.rstrip(os.sep) + os.sep):
            return True
    return False


def add_file(session: dict, path: str | None, root: Path | None,
             cwd: str | None) -> None:
    if not path or not isinstance(path, str):
        return
    rel = rel_path(path, root, cwd)
    files = session["files_edited"]
    if rel in files:
        files.remove(rel)  # keep the most recently edited last
    files.append(rel)


_PATCH_FILE_RE = re.compile(
    r"^\*\*\* (?:Add|Update|Delete) File: (.+?)\s*$|^\*\*\* Move to: (.+?)\s*$",
    re.MULTILINE)


def patch_paths(patch_text: str) -> list[str]:
    """File paths named in a Codex `apply_patch` envelope."""
    if not isinstance(patch_text, str) or "*** " not in patch_text:
        return []
    return [a or b for a, b in _PATCH_FILE_RE.findall(patch_text)]


def todo(text, status) -> dict | None:
    text = clean(text, TODO_LIMIT)
    if not text:
        return None
    return {"text": text, "status": util.normalize_status(status) or "pending"}
