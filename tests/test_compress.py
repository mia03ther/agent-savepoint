"""`savepoint compress`: budget, prefix rule, progress awareness, fidelity."""

import unittest

from helpers import RepoTestCase

from savepoint import compress as compress_mod
from savepoint import snapshot as snap
from savepoint import util
from savepoint.render import render_handoff


def record(plan, **extra):
    rec = {"schema_version": 2, "id": "20261208T080000Z-t", "created_at": "x",
           "goal": "Ship the feature", "decisions": ["d1"], "open_questions": ["q1"],
           "plan": plan, "files_touched": []}
    rec.update(extra)
    return rec


class CompressTest(unittest.TestCase):
    def tokens(self, compressed):
        return util.estimate_tokens(render_handoff(compressed))

    def test_budget_is_measured_on_the_rendered_markdown(self):
        rec = record([f"step {i} " + "word " * 30 for i in range(30)],
                     files_touched=[{"path": f"src/m{i}.py", "status": "M",
                                     "sha256": "ab" * 32} for i in range(40)])
        for budget in (250, 400, 800, 1500, 3000):
            compressed, report = compress_mod.compress_record(rec, budget)
            self.assertLessEqual(self.tokens(compressed), budget, budget)
            self.assertEqual(report["estimated_tokens"], self.tokens(compressed))
            self.assertTrue(report["fits"])

    def test_unknown_status_plan_is_a_strict_prefix(self):
        # Regression: a long step 2 was dropped but a short step 3 was kept,
        # and the output renumbered 3 as 2.
        rec = record(["step one short", "step two " + "x" * 400, "step three short"])
        for budget in range(150, 400, 10):
            compressed, _ = compress_mod.compress_record(rec, budget)
            kept = [s["n"] for s in compressed["plan"]]
            self.assertEqual(kept, list(range(1, len(kept) + 1)), (budget, kept))

    def test_progress_aware_keeps_the_remaining_work(self):
        steps = ([{"text": f"done {i}", "status": "completed"} for i in range(1, 13)]
                 + [{"text": "doing 13", "status": "in_progress"}]
                 + [{"text": f"todo {i}", "status": "pending"} for i in range(14, 21)])
        rec = record(steps)
        full = self.tokens(compress_mod.compress_record(rec, 100000)[0])
        remaining_work = set(range(13, 21))
        seen_partial = False
        for budget in range(full - 80, full + 1, 2):
            compressed, report = compress_mod.compress_record(rec, budget)
            kept = {s["n"] for s in compressed["plan"]}
            if not report["fits"]:                        # core alone is too big
                self.assertEqual(kept, set())
                continue
            self.assertLessEqual(self.tokens(compressed), budget)
            if kept:
                self.assertIn(13, kept)                   # the current step first
            pending = sorted(kept & set(range(14, 21)))
            self.assertEqual(pending, list(range(14, 14 + len(pending))))
            if kept - remaining_work:                     # any completed step kept...
                self.assertTrue(remaining_work <= kept)   # ...only after all remaining work
                done = sorted(kept - remaining_work)
                self.assertEqual(done, list(range(13 - len(done), 13)))  # newest done first
            if 0 < len(kept) < 20:
                seen_partial = True
                text = render_handoff(compressed)
                self.assertIn("omitted (", text)
                self.assertEqual(report["omitted"]["plan steps"], 20 - len(kept))
        self.assertTrue(seen_partial)
        compressed, report = compress_mod.compress_record(rec, full)
        self.assertEqual(len(compressed["plan"]), 20)     # everything fits: keep all
        self.assertEqual(report["fidelity"], 1.0)

    def test_fidelity(self):
        _, report = compress_mod.compress_record({"goal": "G"}, 2000)
        self.assertEqual(report["fidelity"], 1.0)           # was 17.154
        rec = record([f"step {i} " + "y" * 200 for i in range(20)])
        _, report = compress_mod.compress_record(rec, 300)
        self.assertGreater(report["fidelity"], 0.0)
        self.assertLess(report["fidelity"], 1.0)
        self.assertLessEqual(report["kept_chars"], report["total_chars"])

    def test_chinese_content_respects_the_budget(self):
        rec = record([f"第{i}步：把认证模块迁移到基于会话的实现，并补充测试" for i in range(40)],
                     goal="迁移认证模块")
        compressed, report = compress_mod.compress_record(rec, 300)
        self.assertLessEqual(self.tokens(compressed), 300)
        self.assertTrue(report["fits"])

    def test_core_larger_than_budget_is_reported(self):
        rec = record([], goal="g " * 2000)
        compressed, report = compress_mod.compress_record(rec, 100)
        self.assertFalse(report["fits"])
        self.assertEqual(compressed["goal"], rec["goal"])   # never cut
        self.assertTrue(any("mandatory core" in d for d in report["dropped"]))

    def test_long_agent_message_is_cut_not_rewritten(self):
        msg = "Sentence number one. " * 200
        rec = record(["a"], session={"format": "claude-code", "end_state": "incomplete",
                                     "last_agent_message": msg, "todos": []})
        compressed, report = compress_mod.compress_record(rec, 600)
        kept = compressed["session"]["last_agent_message"]
        self.assertTrue(msg.startswith(kept.split(" … [+")[0]))
        self.assertIn(" … [+", kept)
        self.assertTrue(any("cut to" in d for d in report["dropped"]))

    def test_compressed_output_points_to_the_full_savepoint(self):
        compressed, _ = compress_mod.compress_record(record(["a"]), 2000)
        text = render_handoff(compressed)
        self.assertIn(".savepoint/20261208T080000Z-t/HANDOFF.md", text)
        self.assertIn("extractive", text)


class CompressCommandTest(RepoTestCase):
    def test_writes_siblings_and_keeps_the_original(self):
        res = snap.take_snapshot(self.root, goal="G", plan=["a", "b"])
        before = (res.dir / "handoff.json").read_bytes()
        code, out, _ = self.quiet(compress_mod.compress, self.root, None, 500)
        self.assertEqual(code, 0)
        self.assertIn("fidelity", out)
        self.assertTrue((res.dir / "handoff.compressed.json").is_file())
        self.assertTrue((res.dir / "HANDOFF.compressed.md").is_file())
        self.assertEqual((res.dir / "handoff.json").read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
