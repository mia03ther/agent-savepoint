"""Smoke tests for blackbox-handoff v0.1. Stdlib only.

Run:  python -m unittest discover -s tests -v
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from checkpoint import compress as compress_mod  # noqa: E402
from checkpoint import snapshot as snapshot_mod  # noqa: E402
from checkpoint import verify as verify_mod  # noqa: E402
from checkpoint import resume as resume_mod  # noqa: E402


def _git(*args, cwd):
    subprocess.run(["git", *args], cwd=cwd, check=True,
                   capture_output=True, text=True)


class CheckpointTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        _git("init", "-b", "main", cwd=self.root)
        _git("config", "user.email", "test@example.com", cwd=self.root)
        _git("config", "user.name", "Test", cwd=self.root)
        (self.root / "a.py").write_text("print(1)\n", encoding="utf-8")
        _git("add", ".", cwd=self.root)
        _git("commit", "-m", "init", cwd=self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_snapshot_writes_handoff_and_json(self):
        out = snapshot_mod.snapshot(
            self.root, goal="Do the thing", plan=["step one"],
            decisions=["use X"], open_questions=["why?"], agent="claude")
        self.assertTrue((out / "HANDOFF.md").is_file())
        record = json.loads((out / "handoff.json").read_text())
        self.assertEqual(record["goal"], "Do the thing")
        self.assertEqual(record["schema_version"], 1)

    def test_verify_ok_then_stale_after_edit(self):
        (self.root / "a.py").write_text("print(2)\n", encoding="utf-8")
        snapshot_mod.snapshot(self.root, goal="Edit a.py")
        self.assertEqual(verify_mod.verify(self.root), 0)
        (self.root / "a.py").write_text("print(3)\n", encoding="utf-8")
        self.assertEqual(verify_mod.verify(self.root), 1)

    def test_verify_flags_unmentioned_change(self):
        snapshot_mod.snapshot(self.root, goal="Nothing touched")
        (self.root / "b.py").write_text("x=1\n", encoding="utf-8")
        self.assertEqual(verify_mod.verify(self.root), 1)

    def test_compress_stays_within_budget(self):
        record = {
            "schema_version": 1, "id": "t", "created_at": "x",
            "goal": "G", "decisions": ["d1"], "open_questions": ["q1"],
            "plan": [f"step {i} " + "y" * 200 for i in range(20)],
            "files_touched": [{"path": "a.py", "status": "M",
                               "sha256": "ab" * 32}],
        }
        compressed, report = compress_mod.compress_record(record, budget=200)
        self.assertLessEqual(report["estimated_tokens"], 200)
        self.assertEqual(compressed["goal"], "G")
        self.assertEqual(compressed["decisions"], ["d1"])
        self.assertTrue(report["dropped"])
        self.assertLess(report["fidelity"], 1.0)

    def test_resume_without_binary_fails_honestly(self):
        snapshot_mod.snapshot(self.root, goal="Resume me")
        code = resume_mod.resume(self.root, "claude", launch=True)
        # 'claude' is not installed in this environment: must fail
        # loudly, not pretend to launch.
        self.assertNotEqual(code, 0)

    def test_resume_no_launch_only_writes_prompt(self):
        snapshot_mod.snapshot(self.root, goal="Resume me")
        code = resume_mod.resume(self.root, "codex", launch=False)
        self.assertEqual(code, 0)
        self.assertTrue(
            (self.root / ".checkpoint" / "resume-prompt.md").is_file())


if __name__ == "__main__":
    unittest.main()
