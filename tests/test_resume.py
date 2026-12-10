"""`savepoint resume`: prompt contents and how agents are launched.

Agents are replaced by fake executables that record their argv; no real
agent CLI is ever started.
"""

import json
import os
import sys
import unittest
from unittest import mock

from helpers import RepoTestCase

from savepoint import resume as resume_mod
from savepoint import snapshot as snap

FAKE_AGENT = """#!{python}
import json, os, sys
with open(os.environ["FAKE_AGENT_LOG"], "w") as f:
    json.dump(sys.argv[1:], f)
"""


@unittest.skipIf(os.name == "nt", "fake agents are POSIX scripts")
class LaunchTest(RepoTestCase):
    def setUp(self):
        super().setUp()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        for name in ("claude", "codex"):
            path = self.bin / name
            path.write_text(FAKE_AGENT.format(python=sys.executable), encoding="utf-8")
            path.chmod(0o755)
        self.log = self.tmp / "argv.json"
        env = mock.patch.dict(os.environ, {
            "PATH": str(self.bin) + os.pathsep + os.environ.get("PATH", ""),
            "FAKE_AGENT_LOG": str(self.log)})
        env.start()
        self.addCleanup(env.stop)
        snap.take_snapshot(self.root, goal="Resume me", plan=["[x] a", "b"])

    def launch(self, target, **kw):
        code, out, _ = self.quiet(resume_mod.resume, self.root, target, **kw)
        self.assertEqual(code, 0)
        return json.loads(self.log.read_text()), out

    def test_interactive_is_the_default(self):
        argv, _ = self.launch("claude")
        self.assertEqual(len(argv), 1)
        self.assertIn("Resume me", argv[0])
        argv, _ = self.launch("codex")
        self.assertEqual(len(argv), 1)   # `codex "<prompt>"`, not read-only `codex exec`

    def test_exec_mode_and_agent_args(self):
        argv, _ = self.launch("claude", exec_mode=True)
        self.assertEqual(argv[0], "-p")
        argv, out = self.launch("codex", exec_mode=True)
        self.assertEqual(argv[0], "exec")
        self.assertIn("read-only", out)
        argv, out = self.launch("codex", exec_mode=True,
                                agent_args=["--sandbox", "workspace-write"])
        self.assertEqual(argv[:3], ["exec", "--sandbox", "workspace-write"])
        self.assertNotIn("read-only", out)

    def test_huge_prompts_go_through_the_file(self):
        with mock.patch.object(resume_mod, "MAX_ARG_CHARS", 50):
            argv, _ = self.launch("claude")
        self.assertIn("resume-prompt.md", argv[0])
        self.assertLess(len(argv[0]), 600)


class PromptTest(RepoTestCase):
    def prompt(self, **kw):
        code, out, _ = self.quiet(resume_mod.resume, self.root, "claude",
                                  launch=False, **kw)
        self.assertEqual(code, 0)
        return (self.root / ".savepoint" / "resume-prompt.md").read_text(encoding="utf-8"), out

    def test_prompt_contains_verification(self):
        snap.take_snapshot(self.root, goal="Resume me")
        self.write("late.py", "edited after the savepoint\n")
        text, out = self.prompt()
        self.assertIn("## Verification at resume time", text)
        self.assertIn("UNMENTIONED `late.py`", text)
        self.assertIn("1 unmentioned", out)

    def test_budget_uses_the_compressed_savepoint(self):
        snap.take_snapshot(self.root, goal="Resume me",
                           plan=[f"step {i} " + "x" * 300 for i in range(30)])
        text, out = self.prompt(budget=500)
        self.assertIn("Compressed:", text)
        self.assertIn("compressed to", out)

    def test_manual_command_is_shell_safe(self):
        snap.take_snapshot(self.root, goal='$(rm -rf ~) `oops` "quoted"')
        _, out = self.prompt()
        line = next(l for l in out.splitlines() if l.strip().startswith("claude"))
        if os.name != "nt":
            self.assertIn('"$(cat .savepoint/resume-prompt.md)"', line)
        self.assertNotIn("rm -rf", line)

    def test_no_savepoint(self):
        code, _, err = self.quiet(resume_mod.resume, self.root, "claude", launch=False)
        self.assertEqual(code, 2)
        self.assertIn("no savepoint", err)


if __name__ == "__main__":
    unittest.main()
