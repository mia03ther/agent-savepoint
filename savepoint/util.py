"""Shared helpers: token estimation, hashing, git plumbing, savepoint I/O.

No vendor API calls anywhere in this package. Token budgets are estimated
with a dependency-free heuristic (see `estimate_tokens`), so compression
never needs a model call or a tokenizer download.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

SCHEMA_VERSION = 2
SAVEPOINT_DIRNAME = ".savepoint"
PLAN_STATUSES = ("pending", "in_progress", "completed")

# Characters that current tokenizers encode at roughly one token each:
# CJK ideographs, kana, Hangul, CJK/full-width punctuation, plus anything
# outside the BMP (emoji, rare ideographs).
_WIDE_RE = re.compile(
    "[ᄀ-ᇿ⺀-〿぀-ヿ㄀-ㇿ㐀-䶿"
    "一-鿿ꥠ-꥿가-힯豈-﫿︰-﹏"
    "＀-￯\U00010000-\U0010ffff]"
)


def estimate_tokens(text: str) -> int:
    """Rough, dependency-free token estimate.

    Latin text averages about 4 characters per token. CJK characters are
    roughly one token each, so the old "chars / 4" rule under-counted
    Chinese text about 4x and let compressed savepoints blow the budget.
    """
    if not text:
        return 0
    wide = len(_WIDE_RE.findall(text))
    narrow = len(text) - wide
    return wide + (narrow + 3) // 4


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def fingerprint(path: Path) -> str | None:
    """sha256 of a file's content; of its target for a symlink.

    Returns None when the path is missing or is not a regular file or
    symlink (a directory, a submodule checkout).
    """
    try:
        if path.is_symlink():
            target = os.readlink(path)
            return hashlib.sha256(b"symlink:" + os.fsencode(target)).hexdigest()
        if path.is_file():
            return sha256_file(path)
    except OSError:
        return None
    return None


# --- git plumbing -----------------------------------------------------------

def _git(args: list[str], cwd: Path) -> subprocess.CompletedProcess | None:
    """Run git, returning None when git is missing or the call fails hard."""
    try:
        return subprocess.run(
            ["git", *args], cwd=cwd, capture_output=True, timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def _decode(raw: bytes) -> str:
    # surrogateescape keeps non-UTF-8 file names round-trippable.
    return raw.decode("utf-8", errors="surrogateescape")


def _git_out(args: list[str], cwd: Path) -> str | None:
    out = _git(args, cwd)
    if out is None or out.returncode != 0:
        return None
    return _decode(out.stdout).strip()


def git_root(cwd: Path) -> Path | None:
    out = _git_out(["rev-parse", "--show-toplevel"], cwd)
    return Path(out) if out else None


def git_head_sha(root: Path) -> str | None:
    return _git_out(["rev-parse", "--verify", "--quiet", "HEAD"], root)


def git_branch(root: Path) -> str | None:
    """Current branch name, or None when detached or outside a repo."""
    name = _git_out(["rev-parse", "--abbrev-ref", "HEAD"], root)
    return None if name in (None, "", "HEAD") else name


def git_resolve(root: Path, rev: str | None) -> str | None:
    """Full sha of a commit-ish, or None if it does not exist here."""
    if not rev:
        return None
    return _git_out(["rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}"],
                    root)


def git_commit_count(root: Path, old: str, new: str) -> int | None:
    out = _git_out(["rev-list", "--count", f"{old}..{new}"], root)
    try:
        return int(out) if out is not None else None
    except ValueError:
        return None


def _is_savepoint_path(path: str) -> bool:
    return path == SAVEPOINT_DIRNAME or path.startswith(SAVEPOINT_DIRNAME + "/")


def git_status_entries(root: Path) -> list[tuple[str, str]]:
    """(status, path) for every file `git status` reports as touched.

    Uses `--porcelain=v1 -z -uall`: NUL-separated, never quoted (so
    non-ASCII names such as `文档.md` come back verbatim instead of as
    `"\\346\\226\\207..."`), and untracked directories are expanded to
    their files instead of being reported as a bare `dir/`.
    Savepoint files are excluded: the snapshot itself writes there.
    """
    out = _git(["status", "--porcelain=v1", "-z", "-uall"], root)
    if out is None or out.returncode != 0:
        return []
    fields = _decode(out.stdout).split("\0")
    entries: list[tuple[str, str]] = []
    i = 0
    while i < len(fields):
        entry = fields[i]
        i += 1
        if len(entry) < 4:
            continue
        xy, path = entry[:2], entry[3:]
        if "R" in xy or "C" in xy:
            i += 1  # the next field is the rename/copy source path
        if _is_savepoint_path(path):
            continue
        entries.append((xy.strip() or "?", path))
    return entries


def git_diff_entries(root: Path, base: str, head: str = "HEAD"
                     ) -> list[tuple[str, str]]:
    """(status, path) for files changed between two commits."""
    out = _git(["diff", "--name-status", "-z", "--no-renames", base, head],
               root)
    if out is None or out.returncode != 0:
        return []
    fields = _decode(out.stdout).split("\0")
    entries: list[tuple[str, str]] = []
    i = 0
    while i + 1 < len(fields):
        status, path = fields[i], fields[i + 1]
        i += 2
        if not status or _is_savepoint_path(path):
            continue
        entries.append((status[:1], path))
    return entries


def git_status_files(root: Path) -> list[dict]:
    """Uncommitted files: [{path, status, sha256, state}].

    Outside a git repo, or when git is unavailable, returns an empty
    list (never crashes).
    """
    files = []
    for status, path in git_status_entries(root):
        files.append({"path": path, "status": status,
                      "sha256": fingerprint(root / path),
                      "state": "uncommitted"})
    return files


def touched_files(root: Path, base: str | None) -> list[dict]:
    """Everything touched since the task base commit.

    Files changed in commits since `base` are tagged `committed`; files
    with uncommitted changes are tagged `uncommitted` (that wins when a
    file is both). Without a base only uncommitted files are returned.
    """
    by_path: dict[str, dict] = {}
    head = git_head_sha(root)
    if base and head and base != head:
        for status, path in git_diff_entries(root, base, head):
            by_path[path] = {"path": path, "status": status,
                             "sha256": fingerprint(root / path),
                             "state": "committed"}
    for f in git_status_files(root):
        by_path[f["path"]] = f
    return list(by_path.values())


# --- savepoint discovery and I/O --------------------------------------------

def savepoint_root(cwd: Path) -> Path:
    root = git_root(cwd) or cwd
    return root / SAVEPOINT_DIRNAME


def _created_at(savepoint_dir: Path) -> str:
    try:
        return str(_read_json(savepoint_dir / "handoff.json")
                   .get("created_at") or "")
    except (OSError, ValueError):
        return ""


def list_savepoints(cwd: Path) -> list[Path]:
    """Savepoint directories, oldest first.

    Directory names start with a second-resolution UTC stamp, so they sort
    chronologically; savepoints written within the same second are
    ordered by their microsecond `created_at` instead of by slug.
    """
    base = savepoint_root(cwd)
    if not base.is_dir():
        return []
    groups: dict[str, list[Path]] = {}
    for d in base.iterdir():
        if d.is_dir() and not d.name.startswith(".") \
                and (d / "handoff.json").is_file():
            groups.setdefault(d.name[:16], []).append(d)
    ordered: list[Path] = []
    for stamp in sorted(groups):
        group = groups[stamp]
        if len(group) > 1:
            group.sort(key=lambda d: (_created_at(d), d.name))
        ordered += group
    return ordered


def latest_savepoint(cwd: Path) -> Path | None:
    found = list_savepoints(cwd)
    return found[-1] if found else None


def create_unique_dir(parent: Path, name: str) -> Path:
    """mkdir `parent/name`, or `name-2`, `name-3`... if it already exists.

    Two snapshots in the same second with the same goal used to share one
    directory, and the second silently overwrote the first.
    """
    parent.mkdir(parents=True, exist_ok=True)
    for n in range(1, 10000):
        candidate = parent / (name if n == 1 else f"{name}-{n}")
        try:
            candidate.mkdir()
        except FileExistsError:
            continue
        return candidate
    raise RuntimeError(f"could not create a unique savepoint dir for {name}")


def write_text_atomic(path: Path, text: str) -> None:
    """Write via a temp file + rename, so a crash never leaves half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8", errors="surrogateescape",
                  newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def _read_json(path: Path) -> dict:
    with open(path, encoding="utf-8", errors="surrogateescape") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a JSON object")  # noqa: TRY004
    return data


def dump_json(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def load_record(savepoint_dir: Path) -> dict:
    """Load and normalise a savepoint record (schema v1 or v2).

    Raises OSError / ValueError if the file is missing or corrupt.
    """
    return normalize_record(_read_json(savepoint_dir / "handoff.json"))


def save_record(savepoint_dir: Path, record: dict) -> None:
    savepoint_dir.mkdir(parents=True, exist_ok=True)
    write_text_atomic(savepoint_dir / "handoff.json", dump_json(record))


# --- record normalisation ---------------------------------------------------

_STATUS_ALIASES = {
    "completed": "completed", "complete": "completed", "done": "completed",
    "x": "completed", "finished": "completed",
    "in_progress": "in_progress", "inprogress": "in_progress",
    "doing": "in_progress", "active": "in_progress", "current": "in_progress",
    "~": "in_progress", ">": "in_progress", "-": "in_progress",
    "pending": "pending", "todo": "pending", "not_started": "pending",
}

_CHECKBOX_RE = re.compile(r"^\s*\[([ xX~>\-])\]\s*")


def normalize_status(status) -> str | None:
    """Map agent/human status words to pending|in_progress|completed."""
    if status is None:
        return None
    key = str(status).strip().lower().replace("-", "_").replace(" ", "_")
    if str(status).strip() in ("-", "~", ">"):
        key = str(status).strip()
    return _STATUS_ALIASES.get(key)


def parse_plan_step(text: str) -> dict:
    """`"[x] read auth.py"` -> {"text": "read auth.py", "status": "completed"}.

    Steps without a checkbox prefix have an unknown (None) status.
    """
    m = _CHECKBOX_RE.match(text)
    if not m:
        return {"text": text.strip(), "status": None}
    mark = m.group(1)
    status = "pending" if mark == " " else normalize_status(mark)
    return {"text": text[m.end():].strip(), "status": status}


def normalize_plan(items) -> list[dict]:
    """Accept v1 plans (list of strings) and v2 plans (list of dicts)."""
    out: list[dict] = []
    for item in items or []:
        if isinstance(item, str):
            if item.strip():
                out.append({"text": item.strip(), "status": None})
        elif isinstance(item, dict):
            text = item.get("text") or item.get("step") or item.get("content")
            if not text:
                continue
            step = {"text": str(text), "status": normalize_status(item.get("status"))}
            if isinstance(item.get("n"), int):
                step["n"] = item["n"]
            out.append(step)
    return out


def same_steps(a: list[dict], b: list[dict]) -> bool:
    """True when two step lists have the same texts and statuses."""
    return [(s.get("text"), s.get("status")) for s in a or []] == \
        [(s.get("text"), s.get("status")) for s in b or []]


def _str_list(values) -> list[str]:
    return [str(v) for v in values or [] if str(v).strip()]


def normalize_record(record: dict) -> dict:
    rec = dict(record)
    rec["plan"] = normalize_plan(rec.get("plan"))
    files = []
    for f in rec.get("files_touched") or []:
        if isinstance(f, dict) and f.get("path"):
            g = dict(f)
            g.setdefault("status", "?")
            g.setdefault("sha256", None)
            g.setdefault("state", "uncommitted")
            files.append(g)
    rec["files_touched"] = files
    rec["decisions"] = _str_list(rec.get("decisions"))
    rec["open_questions"] = _str_list(rec.get("open_questions"))
    if not isinstance(rec.get("repo"), dict):
        rec["repo"] = {}
    session = rec.get("session")
    if isinstance(session, dict):
        session = dict(session)
        session["todos"] = normalize_plan(session.get("todos"))
        rec["session"] = session
    else:
        rec["session"] = None
    if not isinstance(rec.get("event"), dict):
        rec["event"] = None
    return rec


def dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out = []
    for item in items:
        key = item.strip()
        if key and key not in seen:
            seen.add(key)
            out.append(item)
    return out


def clip(text: str | None, limit: int) -> str | None:
    """Cut text to `limit` characters, marking how much was cut.

    This is extraction, not summarisation: the kept part is verbatim.
    """
    if text is None:
        return None
    text = text.strip()
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + f" … [+{len(text) - limit} chars]"
