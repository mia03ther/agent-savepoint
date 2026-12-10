"""`savepoint snapshot`: inheritance, progress, base commit, transcripts."""

import unittest

from helpers import RepoTestCase

from savepoint import snapshot as snap
from savepoint import util


class SnapshotTest(RepoTestCase):
    def test_record_layout(self):
        res = snap.take_snapshot(self.root, goal="G", plan=["[x] one", "two"])
        self.assertTrue(res.written)
        rec = self.load(res.dir)
        self.assertEqual(rec["schema_version"], 2)
        self.assertEqual(rec["id"], res.dir.name)
        self.assertEqual(rec["plan"], [{"text": "one", "status": "completed"},
                                       {"text": "two", "status": "pending"}])
        self.assertEqual(rec["repo"]["base"], self.base)
        self.assertTrue((res.dir / "HANDOFF.md").is_file())

    def test_auto_inherits_and_appends(self):
        snap.take_snapshot(self.root, goal="G", plan=["a", "b"], decisions=["d1"],
                           open_questions=["q1", "q2"])
        res = snap.take_snapshot(self.root, auto=True, decisions=["d2", "d1"],
                                 open_questions=["q3"], resolve=["q1"], done=["1"],
                                 doing=["2"])
        rec = res.record
        self.assertEqual(rec["goal"], "G")
        # v0.1 replaced the inherited decisions with the new ones
        self.assertEqual(rec["decisions"], ["d1", "d2"])
        self.assertEqual(rec["open_questions"], ["q2", "q3"])
        self.assertEqual([s["status"] for s in rec["plan"]], ["completed", "in_progress"])

    def test_resolve_by_number_and_unknown_question(self):
        snap.take_snapshot(self.root, goal="G", open_questions=["q1", "q2"])
        res = snap.take_snapshot(self.root, auto=True, resolve=["2", "nope"])
        self.assertEqual(res.record["open_questions"], ["q1"])
        self.assertTrue(any("nope" in m for m in res.messages))

    def test_done_out_of_range_is_an_error(self):
        with self.assertRaises(snap.SnapshotError):
            snap.take_snapshot(self.root, goal="G", plan=["a"], done=["3"])

    def test_auto_skips_unchanged_savepoints(self):
        first = snap.take_snapshot(self.root, goal="G", auto=True)
        second = snap.take_snapshot(self.root, auto=True)
        self.assertTrue(first.written)
        self.assertFalse(second.written)
        self.assertEqual(second.dir, first.dir)
        self.write("a.py", "print(2)\n")
        third = snap.take_snapshot(self.root, auto=True)
        self.assertTrue(third.written)
        self.assertEqual(len(util.list_savepoints(self.root)), 2)

    def test_manual_snapshots_are_always_written(self):
        snap.take_snapshot(self.root, goal="G")
        snap.take_snapshot(self.root, goal="G")
        self.assertEqual(len(util.list_savepoints(self.root)), 2)

    def test_committed_work_stays_in_the_savepoint(self):
        snap.take_snapshot(self.root, goal="G")
        self.write("b.py", "x\n")
        self.commit("agent commit")
        self.write("a.py", "print(2)\n")
        rec = snap.take_snapshot(self.root, auto=True).record
        states = {f["path"]: f["state"] for f in rec["files_touched"]}
        self.assertEqual(states, {"b.py": "committed", "a.py": "uncommitted"})
        self.assertEqual(rec["repo"]["base"], self.base)

    def test_new_goal_starts_a_new_base(self):
        snap.take_snapshot(self.root, goal="old task")
        self.write("b.py", "x\n")
        head = self.commit("done")
        rec = snap.take_snapshot(self.root, goal="new task").record
        self.assertEqual(rec["repo"]["base"], head)
        self.assertEqual(rec["files_touched"], [])

    def test_explicit_base_and_bad_base(self):
        self.write("b.py", "x\n")
        self.commit("c2")
        rec = snap.take_snapshot(self.root, goal="G", base=self.base).record
        self.assertEqual([f["path"] for f in rec["files_touched"]], ["b.py"])
        with self.assertRaises(snap.SnapshotError):
            snap.take_snapshot(self.root, goal="G", base="no-such-rev")

    def test_corrupt_previous_savepoint_is_ignored(self):
        res = snap.take_snapshot(self.root, goal="G")
        (res.dir / "handoff.json").write_text("{not json", encoding="utf-8")
        again = snap.take_snapshot(self.root, auto=True, goal="H")
        self.assertTrue(again.written)
        self.assertTrue(any("unreadable" in m for m in again.messages))

    def test_outside_git(self):
        plain = self.tmp / "plain"
        plain.mkdir()
        res = snap.take_snapshot(plain, goal="no git here")
        self.assertEqual(res.record["files_touched"], [])
        self.assertTrue((plain / ".savepoint").is_dir())


class TranscriptSnapshotTest(RepoTestCase):
    def test_goal_and_plan_come_from_the_transcript(self):
        path = self.claude_transcript()
        rec = snap.take_snapshot(self.root, transcript=str(path)).record
        self.assertEqual(rec["goal_source"], "transcript")
        self.assertTrue(rec["goal"].startswith("Migrate the auth module"))
        self.assertIn("[redacted]", rec["goal"])
        self.assertEqual(rec["plan_source"], "transcript")
        self.assertEqual([s["status"] for s in rec["plan"]],
                         ["completed", "completed", "in_progress"])
        self.assertEqual(rec["agent"], "claude-code")
        self.assertEqual(rec["session"]["end_state"], "rate_limited")
        self.assertIn("src/auth.py", rec["session"]["files_edited"])

    def test_alias_finds_the_newest_transcript_for_this_repo(self):
        self.claude_transcript()
        rec = snap.take_snapshot(self.root, transcript="claude").record
        self.assertEqual(rec["session"]["format"], "claude-code")

    def test_missing_transcript_is_a_warning_not_a_crash(self):
        res = snap.take_snapshot(self.root, goal="G", transcript="codex")
        self.assertTrue(res.written)
        self.assertIsNone(res.record["session"])
        self.assertTrue(any("no codex transcript" in m for m in res.messages))

    def test_user_plan_wins_and_todos_are_kept_separately(self):
        path = self.claude_transcript()
        rec = snap.take_snapshot(self.root, goal="G", plan=["my step"],
                                 transcript=str(path)).record
        self.assertEqual(rec["plan_source"], "user")
        self.assertEqual(len(rec["session"]["todos"]), 3)

    def test_transcript_goal_is_refreshed_for_a_new_session(self):
        first = self.claude_transcript()
        snap.take_snapshot(self.root, auto=True, transcript=str(first))
        second = self.fixture("claude_code_tasks.jsonl", self.tmp / "other.jsonl")
        rec = snap.take_snapshot(self.root, auto=True, transcript=str(second)).record
        self.assertEqual(rec["goal"], "Fix the flaky upload test")

    def test_user_goal_survives_a_new_session(self):
        first = self.claude_transcript()
        snap.take_snapshot(self.root, goal="My goal", transcript=str(first))
        second = self.fixture("claude_code_tasks.jsonl", self.tmp / "other.jsonl")
        rec = snap.take_snapshot(self.root, auto=True, transcript=str(second)).record
        self.assertEqual(rec["goal"], "My goal")

    def test_hook_events_override_what_the_transcript_says(self):
        path = self.fixture("claude_code_tasks.jsonl", self.tmp / "t.jsonl")
        rec = snap.take_snapshot(
            self.root, auto=True, transcript=str(path),
            event={"source": "claude-code-hook", "name": "StopFailure",
                   "error": "rate_limit", "detail": "429 Too Many Requests"}).record
        self.assertEqual(rec["session"]["end_state"], "rate_limited")
        self.assertEqual(rec["event"]["error"], "rate_limit")
        rec = snap.take_snapshot(
            self.root, auto=True, transcript=str(path),
            event={"name": "Stop", "last_assistant_message": "All done."}).record
        self.assertEqual(rec["session"]["end_state"], "turn_complete")
        self.assertEqual(rec["session"]["last_agent_message"], "All done.")

    def test_codex_session_commit_becomes_the_base(self):
        self.write("b.py", "x\n")
        self.commit("work")
        self.codex_rollout(BASECOMMIT=self.base)
        rec = snap.take_snapshot(self.root, transcript="codex").record
        self.assertEqual(rec["repo"]["base"], self.base)
        self.assertEqual([f["path"] for f in rec["files_touched"]], ["b.py"])

    def test_handoff_mentions_how_the_session_ended(self):
        path = self.claude_transcript()
        res = snap.take_snapshot(self.root, transcript=str(path))
        text = (res.dir / "HANDOFF.md").read_text(encoding="utf-8")
        self.assertIn("rate / usage limit", text)
        self.assertIn("[~] Migrate the tests", text)
        self.assertIn("Last agent message", text)


if __name__ == "__main__":
    unittest.main()
