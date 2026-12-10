"""`savepoint verify`: claims vs. the real repo."""

import json
import os
import shutil
import stat
import sys
import unittest

from helpers import RepoTestCase

from savepoint import snapshot as snap
from savepoint import util
from savepoint import verify as verify_mod


class VerifyTest(RepoTestCase):
    def check(self):
        return verify_mod.check(self.root)

    def test_recorded_deletion_is_ok(self):
        # Regression: every savepoint containing a deletion failed verify.
        (self.root / "a.py").unlink()
        snap.take_snapshot(self.root, goal="delete a.py")
        result = self.check()
        self.assertTrue(result["ok"])
        self.assertEqual(result["files"][0]["detail"], "deleted, as recorded")

    def test_recreated_file_is_changed(self):
        (self.root / "a.py").unlink()
        snap.take_snapshot(self.root, goal="delete a.py")
        self.write("a.py", "back\n")
        result = self.check()
        self.assertEqual(result["files"][0]["result"], "CHANGED")

    def test_missing_file(self):
        self.write("b.py", "new\n")
        snap.take_snapshot(self.root, goal="G")
        (self.root / "b.py").unlink()
        self.assertEqual(self.check()["summary"]["missing"], 1)

    def test_non_ascii_and_untracked_dirs_verify_ok(self):
        self.write("文档/说明.md", "x")
        snap.take_snapshot(self.root, goal="G")
        result = self.check()
        self.assertTrue(result["ok"], result)

    def test_commits_after_the_savepoint_are_not_false_oks(self):
        self.write("a.py", "print(2)\n")
        snap.take_snapshot(self.root, goal="G")
        self.write("b.py", "x\n")
        self.commit("agent kept working, then crashed")
        result = self.check()
        self.assertFalse(result["ok"])
        self.assertEqual(result["unmentioned"], ["b.py"])
        self.assertEqual(result["head"]["commits_since"], 1)

    def test_savepoint_verifies_from_another_clone(self):
        # Regression: verify used the absolute root recorded at snapshot time.
        self.write("a.py", "print(2)\n")
        snap.take_snapshot(self.root, goal="G")
        clone = self.tmp / "elsewhere"
        shutil.copytree(self.root, clone)

        def _remove_readonly(func, path, _exc):
            os.chmod(path, stat.S_IWRITE)
            func(path)

        if sys.version_info >= (3, 12):
            shutil.rmtree(self.root, onexc=_remove_readonly)
        else:
            shutil.rmtree(self.root, onerror=_remove_readonly)
        result = verify_mod.check(clone)
        self.assertTrue(result["ok"], result)
        self.assertEqual(os.path.realpath(result["root"]), os.path.realpath(clone))

    def test_v1_savepoint_still_verifies(self):
        self.write("a.py", "print(2)\n")
        sha = util.sha256_file(self.root / "a.py")
        util.save_record(self.root / ".savepoint" / "20261208T080000Z-v1", {
            "schema_version": 1, "id": "20261208T080000Z-v1",
            "goal": "G", "plan": ["one"],
            "files_touched": [{"path": "a.py", "status": "M", "sha256": sha}],
            "repo": {"root": "/somewhere/else", "head": self.base}})
        self.assertTrue(self.check()["ok"])

    def test_exit_codes_and_json(self):
        code, _, err = self.quiet(verify_mod.verify, self.root)
        self.assertEqual(code, 2)
        self.assertIn("no savepoint", err)
        snap.take_snapshot(self.root, goal="G")
        code, out, _ = self.quiet(verify_mod.verify, self.root, as_json=True)
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)["ok"])
        self.write("x.py", "x")
        code, out, _ = self.quiet(verify_mod.verify, self.root)
        self.assertEqual(code, 1)
        self.assertIn("UNMENTIONED  x.py", out)

    def test_corrupt_savepoint_exits_2(self):
        res = snap.take_snapshot(self.root, goal="G")
        (res.dir / "handoff.json").write_text("[]", encoding="utf-8")
        code, _, err = self.quiet(verify_mod.verify, self.root, res.dir)
        self.assertEqual(code, 2)
        self.assertIn("cannot read savepoint", err)


if __name__ == "__main__":
    unittest.main()
