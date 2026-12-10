"""Smoke tests for agent-savepoint (the original v0.1 suite). Stdlib only.

Run:  python -m unittest discover -s tests -v
"""

import json
import unittest
from unittest import mock

from helpers import RepoTestCase

from savepoint import compress as compress_mod
from savepoint import resume as resume_mod
from savepoint import snapshot as snapshot_mod
from savepoint import verify as verify_mod


class SavepointTest(RepoTestCase):
    def test_snapshot_writes_handoff_and_json(self):
        out = snapshot_mod.snapshot(
            self.root, goal="Do the thing", plan=["step one"],
            decisions=["use X"], open_questions=["why?"], agent="claude")
        self.assertTrue((out / "HANDOFF.md").is_file())
        record = json.loads((out / "handoff.json").read_text())
        self.assertEqual(record["goal"], "Do the thing")
        self.assertEqual(record["schema_version"], 2)

    def test_verify_ok_then_stale_after_edit(self):
        (self.root / "a.py").write_text("print(2)\n", encoding="utf-8")
        snapshot_mod.snapshot(self.root, goal="Edit a.py")
        self.assertEqual(self.quiet(verify_mod.verify, self.root)[0], 0)
        (self.root / "a.py").write_text("print(3)\n", encoding="utf-8")
        self.assertEqual(self.quiet(verify_mod.verify, self.root)[0], 1)

    def test_verify_flags_unmentioned_change(self):
        snapshot_mod.snapshot(self.root, goal="Nothing touched")
        (self.root / "b.py").write_text("x=1\n", encoding="utf-8")
        self.assertEqual(self.quiet(verify_mod.verify, self.root)[0], 1)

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
        # Pretend the binary is missing: this used to depend on `claude`
        # not being installed, so on a dev machine the test launched a real,
        # interactive Claude Code session.
        with mock.patch("savepoint.resume.shutil.which", return_value=None), \
                mock.patch.object(resume_mod, "subprocess") as launcher:
            code, _, _ = self.quiet(resume_mod.resume, self.root, "claude",
                                    launch=True)
        launcher.run.assert_not_called()
        # must fail loudly, not pretend to launch
        self.assertNotEqual(code, 0)

    def test_resume_no_launch_only_writes_prompt(self):
        snapshot_mod.snapshot(self.root, goal="Resume me")
        code, _, _ = self.quiet(resume_mod.resume, self.root, "codex",
                                launch=False)
        self.assertEqual(code, 0)
        self.assertTrue(
            (self.root / ".savepoint" / "resume-prompt.md").is_file())


if __name__ == "__main__":
    unittest.main()
