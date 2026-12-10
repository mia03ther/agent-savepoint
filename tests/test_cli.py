"""End-to-end: the real CLI in a subprocess, including the hook entry point."""

import json
import os
import shutil
import sys
import unittest

from helpers import REPO, RepoTestCase

from savepoint import util


class CliTest(RepoTestCase):
    def test_full_cycle(self):
        r = self.cli("snapshot", "--goal", "Migrate auth", "--plan", "[x] read",
                     "--plan", "write", "--decisions", "cookies", "--open", "mobile?")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("savepoint written:", r.stdout)
        self.assertEqual(self.cli("verify").returncode, 0)
        self.write("a.py", "print(2)\n")
        r = self.cli("verify", "--json")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(json.loads(r.stdout)["unmentioned"], ["a.py"])
        r = self.cli("snapshot", "--auto", "--done", "2")
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.cli("snapshot", "--auto")
        self.assertIn("savepoint unchanged", r.stdout)
        r = self.cli("compress", "--budget", "400")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("fidelity", r.stdout)
        r = self.cli("list")
        self.assertEqual(len(r.stdout.strip().splitlines()), 2)
        self.assertIn("<- latest", r.stdout)
        r = self.cli("prune", "--keep", "1")
        self.assertIn("removed 1 savepoint(s)", r.stdout)
        self.assertEqual(len(util.list_savepoints(self.root)), 1)

    def test_bad_arguments(self):
        self.assertEqual(self.cli("snapshot", "--base", "nope", "--goal", "g").returncode, 2)
        self.assertEqual(self.cli("compress", "--budget", "0").returncode, 2)
        self.assertEqual(self.cli("verify").returncode, 2)

    def test_resume_passes_agent_args_after_double_dash(self):
        self.cli("snapshot", "--goal", "g")
        r = self.cli("resume", "--into", "codex", "--exec", "--no-launch",
                     "--", "--sandbox", "workspace-write")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("codex exec --sandbox workspace-write", r.stdout)

    def test_transcript_command(self):
        self.claude_transcript()
        r = self.cli("transcript", "claude", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["end_state"], "rate_limited")
        self.assertEqual(self.cli("transcript", "codex").returncode, 2)


class HookTest(RepoTestCase):
    def event(self, **fields):
        data = {"session_id": "abc", "cwd": str(self.root), "permission_mode": "default"}
        data.update(fields)
        return json.dumps(data)

    def test_stop_failure_rate_limit(self):
        transcript = self.claude_transcript("claude_code_tasks.jsonl")
        r = self.cli("hook", "claude-code", stdin=self.event(
            transcript_path=str(transcript), hook_event_name="StopFailure",
            error="rate_limit", error_details="429 Too Many Requests",
            last_assistant_message="API Error: Rate limit reached"), cwd=self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "")        # stdout must stay empty
        rec = self.load(util.latest_savepoint(self.root))
        self.assertTrue(rec["auto"])
        self.assertEqual(rec["event"]["name"], "StopFailure")
        self.assertEqual(rec["event"]["error"], "rate_limit")
        self.assertEqual(rec["session"]["end_state"], "rate_limited")
        self.assertEqual(rec["goal"], "Fix the flaky upload test")

    def test_pre_compact_and_keep_auto(self):
        transcript = self.claude_transcript()
        for i in range(4):
            self.write(f"f{i}.py", "x")       # a change each time, so none is deduped
            r = self.cli("hook", "claude-code", "--keep-auto", "2", stdin=self.event(
                transcript_path=str(transcript), hook_event_name="PreCompact",
                trigger="auto"))
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout, "")
        self.assertEqual(len(util.list_savepoints(self.root)), 2)

    def test_garbage_input_never_fails_the_agent(self):
        for stdin in ("", "not json", "[1, 2]"):
            r = self.cli("hook", "claude-code", stdin=stdin)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout, "")

    def test_codex_notify_payload_argument(self):
        self.codex_rollout()
        payload = json.dumps({"type": "agent-turn-complete", "turn-id": "1",
                              "cwd": str(self.root),
                              "last-assistant-message": "Done for now."})
        r = self.cli("hook", "codex", payload, stdin="")
        self.assertEqual(r.returncode, 0, r.stderr)
        rec = self.load(util.latest_savepoint(self.root))
        self.assertEqual(rec["agent"], "codex")
        self.assertEqual(rec["session"]["format"], "codex")
        self.assertEqual(rec["session"]["last_agent_message"], "Done for now.")

    @unittest.skipIf(os.name == "nt" or shutil.which("bash") is None, "needs bash")
    def test_legacy_stop_hook_script_delegates(self):
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        shim = bin_dir / "savepoint"
        shim.write_text(f'#!/bin/sh\nexec "{sys.executable}" -m savepoint "$@"\n',
                        encoding="utf-8")
        shim.chmod(0o755)
        transcript = self.claude_transcript()
        env = {"PATH": str(bin_dir) + os.pathsep + os.environ.get("PATH", ""),
               "PYTHONPATH": str(REPO)}
        import subprocess
        r = subprocess.run(["bash", str(REPO / "hooks" / "claude-code-stop.sh")],
                           input=self.event(transcript_path=str(transcript),
                                            hook_event_name="Stop"),
                           capture_output=True, text=True, cwd=self.tmp,
                           env={**os.environ, **env}, timeout=60, check=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIsNotNone(util.latest_savepoint(self.root))


if __name__ == "__main__":
    unittest.main()
