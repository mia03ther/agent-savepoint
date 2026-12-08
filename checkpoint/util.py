"""Shared helpers: token estimation, file hashing, checkpoint discovery.

No vendor API calls anywhere in this package. Token budget is estimated
as chars / 4, the standard rough rule, so compression never needs a
model call.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path

SCHEMA_VERSION = 1
CHECKPOINT_DIRNAME = ".checkpoint"


def estimate_tokens(text: str) -> int:
    """Rough token estimate: ~4 characters per token."""
    return max(0, len(text) // 4)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def git_root(cwd: Path) -> Path | None:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=cwd, capture_output=True, text=True, timeout=10,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0:
        return None
    return Path(out.stdout.strip())


def git_head_sha(root: Path) -> str | None:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=root,
            capture_output=True, text=True, timeout=10,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def git_status_files(root: Path) -> list[dict]:
    """Files touched according to `git status --porcelain`.

    Returns [{path, status, sha256 or None}]. Outside a git repo, or
    when git is unavailable, returns an empty list (never crashes).
    Checkpoint files under `.checkpoint/` are excluded: the snapshot
    itself writes there, so counting them would make every verify
    report its own checkpoint as UNMENTIONED.
    """
    try:
        out = subprocess.run(
            ["git", "status", "--porcelain"], cwd=root,
            capture_output=True, text=True, timeout=10,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return []
    if out.returncode != 0:
        return []
    files = []
    for line in out.stdout.splitlines():
        if len(line) < 4:
            continue
        status = line[:2].strip() or "?"
        path = line[3:].strip().strip('"')
        # Renames look like "old -> new"; keep the new path.
        if " -> " in path:
            path = path.split(" -> ", 1)[1]
        if path == CHECKPOINT_DIRNAME or path.startswith(CHECKPOINT_DIRNAME + "/"):
            continue
        full = root / path
        sha = sha256_file(full) if full.is_file() else None
        files.append({"path": path, "status": status, "sha256": sha})
    return files


def checkpoint_root(cwd: Path) -> Path:
    root = git_root(cwd) or cwd
    return root / CHECKPOINT_DIRNAME


def list_checkpoints(cwd: Path) -> list[Path]:
    base = checkpoint_root(cwd)
    if not base.is_dir():
        return []
    dirs = [d for d in base.iterdir()
            if d.is_dir() and (d / "handoff.json").is_file()]
    return sorted(dirs, key=lambda d: d.name)


def latest_checkpoint(cwd: Path) -> Path | None:
    found = list_checkpoints(cwd)
    return found[-1] if found else None


def load_record(checkpoint_dir: Path) -> dict:
    with open(checkpoint_dir / "handoff.json", encoding="utf-8") as f:
        return json.load(f)


def save_record(checkpoint_dir: Path, record: dict) -> None:
    checkpoint_dir.mkdir(parents=True, exist_ok=True)
    with open(checkpoint_dir / "handoff.json", "w", encoding="utf-8") as f:
        json.dump(record, f, ensure_ascii=False, indent=2)
        f.write("\n")
