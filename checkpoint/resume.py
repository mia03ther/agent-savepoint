"""`checkpoint resume --into <claude|codex>`: resume in another agent.

Reads the latest checkpoint (or `--checkpoint <dir>`), writes a
resume prompt (`.checkpoint/resume-prompt.md`), and launches the target
agent's own CLI with the checkpoint as its initial context:

  claude:  `claude "<prompt>"`
  codex:   `codex exec "<prompt>"`

If the target binary is not on PATH, it does NOT fake success: it
prints the exact command to run manually and exits non-zero.
Use `--no-launch` to only write the prompt file (useful for testing
and for agents whose CLI you want to invoke yourself).
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

from . import util
from .snapshot import render_handoff

TARGETS = {
    "claude": {"bin": "claude", "argv": lambda p: ["claude", p]},
    "codex": {"bin": "codex", "argv": lambda p: ["codex", "exec", p]},
}


def build_prompt(record: dict) -> str:
    return (
        "You are resuming a long agent task from a verified checkpoint. "
        "Do not restart from scratch: read the checkpoint below, verify "
        "the files it names still match, then continue from the plan.\n\n"
        + render_handoff(record)
    )


def resume(cwd: Path, target: str, checkpoint_dir: Path | None = None,
           launch: bool = True) -> int:
    if target not in TARGETS:
        print(f"unknown target: {target} (use claude or codex)",
              file=sys.stderr)
        return 2
    if checkpoint_dir is None:
        checkpoint_dir = util.latest_checkpoint(cwd)
    if checkpoint_dir is None or not (checkpoint_dir / "handoff.json").is_file():
        print("no checkpoint found under .checkpoint/", file=sys.stderr)
        return 2

    record = util.load_record(checkpoint_dir)
    prompt = build_prompt(record)
    prompt_path = util.checkpoint_root(cwd) / "resume-prompt.md"
    prompt_path.parent.mkdir(parents=True, exist_ok=True)
    prompt_path.write_text(prompt, encoding="utf-8")
    print(f"checkpoint: {record.get('id')}")
    print(f"resume prompt written to {prompt_path}")

    spec = TARGETS[target]
    argv = spec["argv"](prompt)
    if not launch:
        print("launch skipped (--no-launch). Run this yourself:")
        print("  " + " ".join(f'"{a}"' if " " in a else a for a in argv))
        return 0
    if shutil.which(spec["bin"]) is None:
        print(f"'{spec['bin']}' is not on PATH — cannot launch {target}.",
              file=sys.stderr)
        print("Install the agent CLI, or run this yourself:")
        print("  " + " ".join(f'"{a}"' if " " in a else a for a in argv))
        return 1
    print(f"launching {target}: {' '.join(argv[:2])} ...")
    return subprocess.run(argv).returncode
