"""Native transcript importers (Claude Code, Codex).

`parse_transcript(path)` reads a transcript and returns a plain dict
("session") with what a resuming agent needs: the first and last user
prompt, the agent's last message, its own todo list / plan with
statuses, the files it edited, and how the session ended (finished,
killed mid-turn, interrupted, rate-limited, context full, API error).

Pure extraction: nothing is summarised and no model is called.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from . import claude_code, codex
from .common import END_STATES, is_within, iter_json_lines

__all__ = [
    "END_STATES",
    "FORMATS",
    "agent_name",
    "detect_format",
    "find_latest",
    "parse_transcript",
    "resolve_transcript",
]

FORMATS = ("claude-code", "codex")
_ALIASES = {"claude": "claude-code", "claude-code": "claude-code",
            "claude_code": "claude-code", "cc": "claude-code",
            "codex": "codex"}


class TranscriptError(Exception):
    pass


def agent_name(name: str | None) -> str | None:
    """Normalise `claude` / `claude-code` / `codex` to a format name."""
    if not name:
        return None
    return _ALIASES.get(name.strip().lower())


def detect_format(path: Path) -> str | None:
    p = str(path).replace("\\", "/")
    if "/.claude/projects/" in p:
        return "claude-code"
    if "/.codex/" in p or Path(p).name.startswith("rollout-"):
        return "codex"
    if path.suffix == ".json":
        return "codex"  # TypeScript-era Codex sessions were single JSON files
    try:
        for i, obj in enumerate(iter_json_lines(path)):
            if i >= 200:
                break
            if obj.get("type") in codex.ENVELOPE_TYPES and "payload" in obj:
                return "codex"
            if "sessionId" in obj or (
                    obj.get("type") in ("user", "assistant", "summary")
                    and ("uuid" in obj or "message" in obj)):
                return "claude-code"
            if obj.get("type") in codex.RESPONSE_TYPES \
                    or (i == 0 and "instructions" in obj):
                return "codex"
    except OSError:
        return None
    return None


def parse_transcript(path: Path | str, root: Path | None = None,
                     fmt: str | None = None) -> dict:
    """Parse a transcript; raises TranscriptError if it cannot be read."""
    path = Path(path).expanduser()
    if not path.is_file():
        raise TranscriptError(f"transcript not found: {path}")
    fmt = agent_name(fmt) or detect_format(path)
    if fmt == "claude-code":
        return claude_code.parse(path, root)
    if fmt == "codex":
        return codex.parse(path, root)
    raise TranscriptError(f"unrecognised transcript format: {path}")


# --- locating the newest transcript for a repo ------------------------------

def claude_home() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def encode_claude_project(path: str) -> str:
    """Claude Code names a project dir after its cwd: `/a/b.c` -> `-a-b-c`."""
    return re.sub(r"[^A-Za-z0-9]", "-", path)


def _mtime(p: Path) -> float:
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


def _first_value(path: Path, getter, max_lines: int = 60):
    try:
        for i, obj in enumerate(iter_json_lines(path)):
            if i >= max_lines:
                break
            value = getter(obj)
            if value:
                return value
    except OSError:
        return None
    return None


def _claude_cwd(path: Path) -> str | None:
    return _first_value(path, lambda o: o.get("cwd") if isinstance(o.get("cwd"), str) else None)


def _codex_cwd(path: Path) -> str | None:
    def get(o):
        payload = o.get("payload") if isinstance(o.get("payload"), dict) else o
        return payload.get("cwd") if isinstance(payload.get("cwd"), str) else None
    return _first_value(path, get, max_lines=5)


def _find_claude(root: Path) -> Path | None:
    projects = claude_home() / "projects"
    if not projects.is_dir():
        return None
    names = {encode_claude_project(str(root))}
    try:
        names.add(encode_claude_project(str(root.resolve())))
    except OSError:
        pass
    exact, nested = [], []
    for d in projects.iterdir():
        if not d.is_dir():
            continue
        if d.name in names:
            exact.append(d)
        elif any(d.name.startswith(n + "-") for n in names):
            nested.append(d)   # sessions started in a sub-directory
    files = [f for d in exact + nested for f in d.glob("*.jsonl")]
    files.sort(key=_mtime, reverse=True)
    for f in files:
        cwd = _claude_cwd(f)
        if is_within(cwd, root) or (cwd is None and f.parent in exact):
            return f
    # Fallback: very long paths get shortened by Claude Code; check the
    # newest transcripts' recorded cwd instead of trusting dir names.
    newest = sorted(projects.glob("*/*.jsonl"), key=_mtime, reverse=True)
    for f in newest[:300]:
        if is_within(_claude_cwd(f), root):
            return f
    return None


def _find_codex(root: Path) -> Path | None:
    sessions = codex_home() / "sessions"
    if not sessions.is_dir():
        return None
    files = list(sessions.rglob("rollout-*.jsonl")) + list(sessions.glob("rollout-*.json"))
    files.sort(key=_mtime, reverse=True)
    for f in files[:500]:
        if is_within(_codex_cwd(f), root):
            return f
    return None


def find_latest(agent: str, root: Path) -> Path | None:
    """Newest transcript of `agent` whose session ran inside `root`."""
    fmt = agent_name(agent)
    if fmt == "claude-code":
        return _find_claude(root)
    if fmt == "codex":
        return _find_codex(root)
    raise TranscriptError(f"unknown agent: {agent} (use claude or codex)")


def resolve_transcript(arg: str, root: Path) -> Path:
    """`claude` / `codex` -> newest transcript for this repo; else a path."""
    fmt = agent_name(arg)
    candidate = Path(arg).expanduser()
    if fmt and not candidate.is_file():
        found = find_latest(fmt, root)
        if found is None:
            home = claude_home() if fmt == "claude-code" else codex_home()
            raise TranscriptError(
                f"no {fmt} transcript found for {root} under {home}")
        return found
    if not candidate.is_absolute():
        candidate = Path.cwd() / candidate
    if not candidate.is_file():
        raise TranscriptError(f"transcript not found: {candidate}")
    return candidate
