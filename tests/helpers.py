"""Shared test helpers. Stdlib only.

Every test runs in a throw-away git repo with its own CLAUDE_CONFIG_DIR
and CODEX_HOME, so nothing reads or writes the real agent homes, and no
test ever launches a real agent CLI.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures"
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))


def git(*args, cwd) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True,
                          capture_output=True, text=True).stdout.strip()


class RepoTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.tmp = Path(self._tmp.name).resolve()
        self.root = self.tmp / "repo"
        self.root.mkdir()
        git("init", "-q", "-b", "main", cwd=self.root)
        git("config", "user.email", "test@example.com", cwd=self.root)
        git("config", "user.name", "Test", cwd=self.root)
        git("config", "commit.gpgsign", "false", cwd=self.root)
        self.write("a.py", "print(1)\n")
        self.base = self.commit("init")
        self.claude_home = self.tmp / "claude-home"
        self.codex_home = self.tmp / "codex-home"
        env = mock.patch.dict(os.environ, {
            "CLAUDE_CONFIG_DIR": str(self.claude_home),
            "CODEX_HOME": str(self.codex_home),
        })
        env.start()
        self.addCleanup(env.stop)

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, rel: str, text: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def commit(self, message: str) -> str:
        git("add", "-A", cwd=self.root)
        git("commit", "-q", "-m", message, cwd=self.root)
        return git("rev-parse", "HEAD", cwd=self.root)

    def fixture(self, name: str, dest: Path, **replace) -> Path:
        """Copy a transcript fixture, pointing its paths at this repo."""
        text = (FIXTURES / name).read_text(encoding="utf-8")
        text = text.replace("/work/demo", json.dumps(str(self.root))[1:-1])
        for old, new in replace.items():
            text = text.replace(old, new)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8")
        return dest

    def claude_transcript(self, name: str = "claude_code_session.jsonl",
                          session: str = "sess-1") -> Path:
        from savepoint.transcripts import encode_claude_project
        folder = self.claude_home / "projects" / encode_claude_project(str(self.root))
        return self.fixture(name, folder / f"{session}.jsonl")

    def codex_rollout(self, name: str = "codex_rollout.jsonl", **replace) -> Path:
        dest = self.codex_home / "sessions" / "2026" / "12" / "08" / \
            "rollout-2026-12-08T09-00-00-0199c0de.jsonl"
        return self.fixture(name, dest, **replace)

    def quiet(self, fn, *args, **kwargs):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            result = fn(*args, **kwargs)
        return result, out.getvalue(), err.getvalue()

    def cli(self, *args, stdin: str | None = None, cwd: Path | None = None,
            env: dict | None = None) -> subprocess.CompletedProcess:
        """Run `python -m savepoint` in a subprocess."""
        full_env = dict(os.environ)
        full_env["PYTHONPATH"] = str(REPO) + os.pathsep + full_env.get("PYTHONPATH", "")
        full_env.update(env or {})
        return subprocess.run(
            [sys.executable, "-m", "savepoint", *args], cwd=cwd or self.root,
            input=stdin, capture_output=True, text=True, env=full_env,
            timeout=60, check=False)

    def load(self, savepoint_dir: Path) -> dict:
        return json.loads((savepoint_dir / "handoff.json").read_text(encoding="utf-8"))
