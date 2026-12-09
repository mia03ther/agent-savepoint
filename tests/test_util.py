"""Helpers: token estimate, git parsing, savepoint ordering, normalisation."""

import json
import unittest

from helpers import RepoTestCase, git

from savepoint import util


class TokenEstimateTest(unittest.TestCase):
    def test_latin_text_is_about_four_chars_per_token(self):
        self.assertEqual(util.estimate_tokens(""), 0)
        self.assertEqual(util.estimate_tokens("abcd" * 100), 100)

    def test_cjk_counts_one_token_per_character(self):
        # Regression: chars/4 under-counted Chinese about 4x.
        text = "把认证模块迁移到基于会话的实现"
        self.assertEqual(util.estimate_tokens(text), len(text))

    def test_mixed_text(self):
        self.assertEqual(util.estimate_tokens("修复 bug"), 2 + 1)


class PlanParsingTest(unittest.TestCase):
    def test_checkbox_prefixes(self):
        self.assertEqual(util.parse_plan_step("[x] done it"),
                         {"text": "done it", "status": "completed"})
        self.assertEqual(util.parse_plan_step("[~] doing"),
                         {"text": "doing", "status": "in_progress"})
        self.assertEqual(util.parse_plan_step("[ ] later"),
                         {"text": "later", "status": "pending"})
        self.assertEqual(util.parse_plan_step("plain"),
                         {"text": "plain", "status": None})

    def test_v1_records_are_upgraded_in_memory(self):
        rec = util.normalize_record({"plan": ["a", "b"], "files_touched": [
            {"path": "x.py", "status": "M", "sha256": "00"}]})
        self.assertEqual(rec["plan"], [{"text": "a", "status": None},
                                       {"text": "b", "status": None}])
        self.assertEqual(rec["files_touched"][0]["state"], "uncommitted")
        self.assertIsNone(rec["session"])

    def test_status_aliases(self):
        for word, status in (("done", "completed"), ("in-progress", "in_progress"),
                             ("TODO", "pending"), ("bogus", None)):
            self.assertEqual(util.normalize_status(word), status, word)


class GitParsingTest(RepoTestCase):
    def test_non_ascii_and_spaces_are_not_quoted(self):
        # Regression: `"\\346\\226\\207..."` was recorded and verify said MISSING.
        self.write("文档.md", "x")
        self.write("my file.py", "y")
        paths = {p for _, p in util.git_status_entries(self.root)}
        self.assertEqual(paths, {"文档.md", "my file.py"})

    def test_untracked_directory_is_expanded(self):
        # Regression: `pkg/` was recorded as one entry with no hash.
        self.write("pkg/m.py", "z")
        self.write("pkg/sub/n.py", "z")
        files = util.git_status_files(self.root)
        self.assertEqual(sorted(f["path"] for f in files), ["pkg/m.py", "pkg/sub/n.py"])
        self.assertTrue(all(f["sha256"] for f in files))

    def test_rename_keeps_new_path(self):
        git("mv", "a.py", "b.py", cwd=self.root)
        entries = util.git_status_entries(self.root)
        self.assertEqual([p for _, p in entries], ["b.py"])

    def test_savepoint_dir_is_excluded(self):
        self.write(".savepoint/x/handoff.json", "{}")
        self.assertEqual(util.git_status_entries(self.root), [])

    def test_touched_files_splits_committed_and_uncommitted(self):
        self.write("c.py", "committed\n")
        self.commit("agent commit")
        self.write("a.py", "print(2)\n")
        files = {f["path"]: f for f in util.touched_files(self.root, self.base)}
        self.assertEqual(files["c.py"]["state"], "committed")
        self.assertEqual(files["c.py"]["status"], "A")
        self.assertEqual(files["a.py"]["state"], "uncommitted")

    def test_outside_a_repo_never_crashes(self):
        plain = self.tmp / "plain"
        plain.mkdir()
        self.assertIsNone(util.git_root(plain))
        self.assertEqual(util.git_status_files(plain), [])
        self.assertEqual(util.touched_files(plain, None), [])


class SavepointIOTest(RepoTestCase):
    def test_unique_dirs_never_overwrite(self):
        base = self.root / ".savepoint"
        a = util.create_unique_dir(base, "20261208T080000Z-x")
        b = util.create_unique_dir(base, "20261208T080000Z-x")
        self.assertNotEqual(a, b)
        self.assertEqual(b.name, "20261208T080000Z-x-2")

    def test_same_second_savepoints_order_by_created_at(self):
        # Regression: the slug decided which one was "latest".
        base = self.root / ".savepoint"
        for name, created in (("20261208T080000Z-zzz", "2026-12-08T08:00:00.100000Z"),
                              ("20261208T080000Z-aaa", "2026-12-08T08:00:00.900000Z"),
                              ("20261208T075959Z-old", "2026-12-08T07:59:59.000000Z")):
            util.save_record(base / name, {"id": name, "created_at": created})
        names = [d.name for d in util.list_savepoints(self.root)]
        self.assertEqual(names, ["20261208T075959Z-old", "20261208T080000Z-zzz",
                                 "20261208T080000Z-aaa"])

    def test_incomplete_savepoint_dirs_are_ignored(self):
        (self.root / ".savepoint" / "20261208T080000Z-half").mkdir(parents=True)
        self.assertEqual(util.list_savepoints(self.root), [])

    def test_atomic_write_leaves_no_temp_files(self):
        target = self.root / "out" / "f.json"
        util.write_text_atomic(target, json.dumps({"a": 1}))
        self.assertEqual([p.name for p in target.parent.iterdir()], ["f.json"])

    def test_clip_marks_what_was_cut(self):
        self.assertEqual(util.clip("abcdef", 10), "abcdef")
        self.assertEqual(util.clip("abcdefghij" * 3, 10), "abcdefghij … [+20 chars]")


if __name__ == "__main__":
    unittest.main()
