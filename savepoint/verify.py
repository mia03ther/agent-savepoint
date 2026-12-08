"""`savepoint verify`: does the savepoint still match the real files?

For every file claimed in the savepoint, checks:
  - OK      — file exists and its sha256 matches the recorded one
  - CHANGED — file exists but content differs (stale claim)
  - MISSING — file no longer exists
Also reports files that `git status` shows as touched but the
savepoint never mentioned.

Exit code 0 = all claims verified; 1 = any stale/missing claim or any
unmentioned change; 2 = savepoint not found / unreadable.
"""

from __future__ import annotations

import sys
from pathlib import Path

from . import util


def verify(cwd: Path, savepoint_dir: Path | None = None) -> int:
    if savepoint_dir is None:
        savepoint_dir = util.latest_savepoint(cwd)
    if savepoint_dir is None or not (savepoint_dir / "handoff.json").is_file():
        print("no savepoint found under .savepoint/", file=sys.stderr)
        return 2

    record = util.load_record(savepoint_dir)
    root = Path(record.get("repo", {}).get("root") or util.git_root(cwd) or cwd)
    print(f"savepoint: {record.get('id')}  ({savepoint_dir})")

    stale = missing = ok = 0
    claimed = {f["path"] for f in record.get("files_touched") or []}
    for f in record.get("files_touched") or []:
        path = root / f["path"]
        if not path.is_file():
            print(f"  MISSING  {f['path']} (recorded, now gone)")
            missing += 1
            continue
        current = util.sha256_file(path)
        if f.get("sha256") and current != f["sha256"]:
            print(f"  CHANGED  {f['path']} (content differs from savepoint)")
            stale += 1
        else:
            print(f"  OK       {f['path']}")
            ok += 1

    current_files = {f["path"] for f in util.git_status_files(root)}
    unmentioned = sorted(current_files - claimed)
    for path in unmentioned:
        print(f"  UNMENTIONED  {path} (touched since, not in savepoint)")

    print(f"summary: {ok} ok, {stale} changed, {missing} missing, "
          f"{len(unmentioned)} unmentioned")
    return 0 if (stale == 0 and missing == 0 and not unmentioned) else 1
