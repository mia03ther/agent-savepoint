"""`savepoint verify`: does the savepoint still match the real files?

For every file claimed in the savepoint, checks:
  - OK          file exists and its sha256 matches the recorded one
                (or it was recorded as deleted and is still gone)
  - CHANGED     content differs from the savepoint, or a file recorded
                as deleted exists again
  - MISSING     file no longer exists
Also reports files touched since the savepoint that it never mentioned:
uncommitted changes *and* files changed in commits made after it (a
commit used to hide them, which produced false OKs).

Paths are resolved against the repo the savepoint lives in, not the
absolute path recorded at snapshot time, so a committed savepoint can be
verified from another clone or machine.

Exit code 0 = all claims verified; 1 = any stale/missing claim or any
unmentioned change; 2 = savepoint not found / unreadable.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from . import util


def _repo_root(cwd: Path, savepoint_dir: Path, record: dict) -> Path:
    parent = savepoint_dir.resolve().parent
    if parent.name == util.SAVEPOINT_DIRNAME:
        return parent.parent
    root = util.git_root(cwd)
    if root:
        return root
    recorded = (record.get("repo") or {}).get("root")
    if recorded and Path(recorded).is_dir():
        return Path(recorded)
    return cwd


def check(cwd: Path, savepoint_dir: Path | None = None) -> dict:
    """Structured verification result. Raises LookupError when there is no
    savepoint, OSError / ValueError when it cannot be read."""
    cwd = Path(cwd)
    if savepoint_dir is None:
        savepoint_dir = util.latest_savepoint(cwd)
    if savepoint_dir is None or not (Path(savepoint_dir) / "handoff.json").is_file():
        raise LookupError("no savepoint found under .savepoint/")
    savepoint_dir = Path(savepoint_dir)
    record = util.load_record(savepoint_dir)
    root = _repo_root(cwd, savepoint_dir, record)

    files = []
    for f in record["files_touched"]:
        path = root / f["path"]
        recorded = f.get("sha256")
        exists = os.path.lexists(path)
        current = util.fingerprint(path) if exists else None
        if recorded is None:
            if not exists:
                gone = "deleted" if "D" in str(f.get("status")) else "absent"
                result, detail = "OK", f"{gone}, as recorded"
            elif current is None:
                result, detail = "OK", "not a regular file"
            else:
                result, detail = "CHANGED", "exists again; the savepoint recorded it as deleted"
        elif not exists:
            result, detail = "MISSING", "recorded, now gone"
        elif current != recorded:
            result, detail = "CHANGED", "content differs from savepoint"
        else:
            result, detail = "OK", None
        files.append({"path": f["path"], "result": result, "detail": detail})

    touched = {p for _, p in util.git_status_entries(root)}
    saved_head = (record.get("repo") or {}).get("head")
    head_now = util.git_head_sha(root)
    head = {"saved": saved_head, "current": head_now, "commits_since": None,
            "note": None}
    if saved_head and head_now and saved_head != head_now:
        if util.git_resolve(root, saved_head):
            head["commits_since"] = util.git_commit_count(root, saved_head, head_now)
            touched |= {p for _, p in util.git_diff_entries(root, saved_head, head_now)}
        else:
            head["note"] = ("the savepoint's HEAD is not in this repo; files "
                            "changed by commits since then cannot be checked")
    claimed = {f["path"] for f in record["files_touched"]}
    unmentioned = sorted(touched - claimed)

    counts = {"ok": 0, "changed": 0, "missing": 0}
    for f in files:
        counts[f["result"].lower()] += 1
    counts["unmentioned"] = len(unmentioned)
    return {
        "savepoint": record.get("id"),
        "dir": str(savepoint_dir),
        "root": str(root),
        "head": head,
        "files": files,
        "unmentioned": unmentioned,
        "summary": counts,
        "ok": counts["changed"] == 0 and counts["missing"] == 0 and not unmentioned,
    }


def verify(cwd: Path, savepoint_dir: Path | None = None,
           as_json: bool = False) -> int:
    try:
        result = check(cwd, savepoint_dir)
    except LookupError as e:
        print(str(e), file=sys.stderr)
        return 2
    except (OSError, ValueError) as e:
        print(f"cannot read savepoint: {e}", file=sys.stderr)
        return 2

    if as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["ok"] else 1

    print(f"savepoint: {result['savepoint']}  ({result['dir']})")
    head = result["head"]
    if head["commits_since"]:
        print(f"  HEAD moved: {head['saved'][:12]} -> {head['current'][:12]} "
              f"({head['commits_since']} commit(s) since the savepoint)")
    if head["note"]:
        print(f"  note: {head['note']}")
    for f in result["files"]:
        tail = f" ({f['detail']})" if f["detail"] else ""
        print(f"  {f['result']:<8} {f['path']}{tail}")
    for path in result["unmentioned"]:
        print(f"  UNMENTIONED  {path} (touched since, not in savepoint)")
    s = result["summary"]
    print(f"summary: {s['ok']} ok, {s['changed']} changed, {s['missing']} "
          f"missing, {s['unmentioned']} unmentioned")
    return 0 if result["ok"] else 1
