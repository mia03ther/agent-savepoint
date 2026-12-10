"""`savepoint resume --into <claude|codex>`: resume in another agent.

Reads the latest savepoint (or `--savepoint <dir>`), verifies it against
the repo, writes a resume prompt (`.savepoint/resume-prompt.md`), and
launches the target agent's own CLI with it as the first message:

  claude:  `claude "<prompt>"`        (`--exec`: `claude -p "<prompt>"`)
  codex:   `codex "<prompt>"`         (`--exec`: `codex exec "<prompt>"`)

Interactive is the default for both, so you can keep working with the
resumed agent. `codex exec` runs in a read-only sandbox unless you pass
`--sandbox workspace-write` (put agent flags after `--`), which is why it
is no longer the default.

`--budget N` puts the compressed savepoint (see `compress`) in the prompt
instead of the full one. If the target binary is not on PATH it does NOT
fake success: it prints the exact command to run and exits non-zero.
`--no-launch` only writes the prompt.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from . import util
from . import verify as verify_mod
from .compress import compress_record
from .render import render_handoff

TARGETS: dict[str, dict] = {
    "claude": {"bin": "claude", "interactive": [], "exec": ["-p"]},
    "codex": {"bin": "codex", "interactive": [], "exec": ["exec"]},
}
# Linux caps a single argv string at 128 KiB; stay well below it. Windows
# launches npm shims through cmd.exe, where a long multi-line argument is
# both too long and unsafe, so it always gets the short pointer prompt.
MAX_ARG_CHARS = 100_000


def build_prompt(record: dict, verification: dict | None = None) -> str:
    parts = [
        ("You are resuming a long agent task from a savepoint written by "
         "agent-savepoint. Do not restart from scratch: read the savepoint "
         "below, check the files it names still match, then continue from "
         "the first plan step not marked [x]."),
    ]
    if verification is not None:
        parts.append(_verification_text(verification))
    parts.append(render_handoff(record))
    return "\n\n".join(parts)


def _verification_text(result: dict) -> str:
    s = result["summary"]
    lines = ["## Verification at resume time", "",
             (f"{s['ok']} ok, {s['changed']} changed, {s['missing']} missing, "
              f"{s['unmentioned']} unmentioned.")]
    head = result.get("head") or {}
    if head.get("commits_since"):
        lines.append(f"HEAD moved {head['commits_since']} commit(s) since the savepoint.")
    for f in result["files"]:
        if f["result"] != "OK":
            lines.append(f"- {f['result']} `{f['path']}`: {f['detail']}")
    for path in result["unmentioned"]:
        lines.append(f"- UNMENTIONED `{path}`: changed after the savepoint; "
                     "inspect it before trusting the plan")
    if result["ok"]:
        lines.append("Every file claim still matches the repo.")
    return "\n".join(lines)


def pointer_prompt(prompt_path: Path) -> str:
    return (f"Resume the long-running task described in the savepoint file "
            f"{prompt_path}. Read that file first: it lists the goal, the plan "
            "with progress, the files already touched and the open questions. "
            "Do not restart from scratch.")


def _manual_command(bin_name: str, mode_args: list[str], agent_args: list[str],
                    prompt_path: Path, cwd: Path) -> str:
    try:
        shown = prompt_path.relative_to(cwd)
    except ValueError:
        shown = prompt_path
    if os.name == "nt":
        return " ".join([bin_name, *mode_args, *agent_args]) \
            + f' "{pointer_prompt(shown)}"'
    command = shlex.join([bin_name, *mode_args, *agent_args])
    return f'{command} "$(cat {shlex.quote(str(shown))})"'


def resume(cwd: Path, target: str, savepoint_dir: Path | None = None,
           launch: bool = True, *, budget: int | None = None,
           exec_mode: bool = False, agent_args: list[str] | None = None) -> int:
    if target not in TARGETS:
        print(f"unknown target: {target} (use claude or codex)", file=sys.stderr)
        return 2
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

    try:
        verification = verify_mod.check(cwd, savepoint_dir)
    except (LookupError, OSError, ValueError):
        verification = None
    if budget:
        record, report = compress_record(record, budget)
        print(f"compressed to ~{report['estimated_tokens']} tokens "
              f"(budget {budget}, fidelity {report['fidelity']})")
    prompt = build_prompt(record, verification)
    prompt_path = util.savepoint_root(cwd) / "resume-prompt.md"
    util.write_text_atomic(prompt_path, prompt)
    print(f"savepoint: {record.get('id')}")
    if verification is not None and not verification["ok"]:
        s = verification["summary"]
        print(f"verification: {s['changed']} changed, {s['missing']} missing, "
              f"{s['unmentioned']} unmentioned (details are in the prompt)")
    print(f"resume prompt written to {prompt_path}")

    spec = TARGETS[target]
    mode_args = spec["exec" if exec_mode else "interactive"]
    agent_args = list(agent_args or [])
    manual = _manual_command(spec["bin"], mode_args, agent_args, prompt_path,
                             Path(cwd))
    if not launch:
        print("launch skipped (--no-launch). Run this yourself:")
        print("  " + manual)
        return 0
    binary = shutil.which(spec["bin"])
    if binary is None:
        print(f"'{spec['bin']}' is not on PATH — cannot launch {target}.",
              file=sys.stderr)
        print("Install the agent CLI, or run this yourself:")
        print("  " + manual)
        return 1
    message = prompt
    if os.name == "nt" or len(prompt) > MAX_ARG_CHARS:
        message = pointer_prompt(prompt_path)
    if target == "codex" and exec_mode and not any(
            a.startswith(("--sandbox", "-s", "--full-auto", "--dangerously"))
            for a in agent_args):
        print("note: `codex exec` is read-only by default; pass "
              "`-- --sandbox workspace-write` to let it edit files.")
    argv = [binary, *mode_args, *agent_args, message]
    print(f"launching {target}: {' '.join([spec['bin'], *mode_args, *agent_args])} ...")
    try:
        return subprocess.run(argv, cwd=util.git_root(Path(cwd)) or cwd,
                              check=False).returncode
    except OSError as e:
        print(f"could not launch {target}: {e}", file=sys.stderr)
        print("Run this yourself:")
        print("  " + manual)
        return 1
