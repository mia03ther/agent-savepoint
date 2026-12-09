"""Native transcript importers (Claude Code, Codex)."""

import json
import unittest
from pathlib import Path

from helpers import FIXTURES, RepoTestCase

from savepoint import transcripts
from savepoint.transcripts import common

ROOT = Path("/work/demo")


def parse(name):
    return transcripts.parse_transcript(FIXTURES / name, root=ROOT)


class ClaudeCodeTest(unittest.TestCase):
    def test_full_session(self):
        s = parse("claude_code_session.jsonl")
        self.assertEqual(s["format"], "claude-code")
        self.assertEqual(s["session_id"], "5f0c6a2e-1111-4c0d-9a51-claude000001")
        self.assertEqual(s["git_branch"], "feature/sessions")
        self.assertEqual(s["model"], "claude-opus-5-5")
        self.assertTrue(s["first_prompt"].startswith("Migrate the auth module"))
        self.assertNotIn("sk-test", s["first_prompt"])         # secret scrubbed
        self.assertEqual(s["last_prompt"], "continue, and add tests for the cookie path")
        self.assertEqual(s["last_agent_message"], "Session store done; moving on to the tests.")
        self.assertEqual(s["todo_source"], "TodoWrite")
        self.assertEqual([t["status"] for t in s["todos"]],
                         ["completed", "completed", "in_progress"])
        # the failed Write is not counted until the retry succeeded; the
        # subagent's edit is; paths are repo-relative
        self.assertEqual(s["files_edited"], ["src/auth.py", "src/session.py",
                                             "docs/notes.md", "tests/test_auth.py"])
        self.assertEqual(s["end_state"], "rate_limited")
        self.assertIn("Rate limit", s["end_detail"])
        stats = s["stats"]
        self.assertEqual(stats["user_prompts"], 2)     # compact summary and /compact skipped
        self.assertEqual(stats["compactions"], 1)
        self.assertEqual(stats["api_errors"], 1)
        self.assertEqual(stats["invalid_lines"], 1)    # cut-off last line

    def test_task_tools_and_killed_mid_tool(self):
        s = parse("claude_code_tasks.jsonl")
        self.assertEqual(s["todo_source"], "TaskCreate/TaskUpdate")
        self.assertEqual([(t["text"], t["status"]) for t in s["todos"]], [
            ("Reproduce the flake", "completed"),
            ("Fix the race", "in_progress"),
            ("Add a regression test", "pending")])
        self.assertEqual(s["files_edited"], ["src/upload.py"])
        self.assertEqual(s["end_state"], "incomplete")

    def test_interrupted_by_user(self):
        lines = [
            {"type": "user", "sessionId": "s", "message": {"role": "user", "content": "go"}},
            {"type": "assistant", "sessionId": "s", "message": {"role": "assistant", "content": [
                {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "make"}}]}},
            {"type": "user", "sessionId": "s", "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "t1", "is_error": True,
                 "content": "The user doesn't want to proceed with this tool use."},
                {"type": "text", "text": "[Request interrupted by user for tool use]"}]}},
        ]
        s = self._parse_lines(lines, "s.jsonl")
        self.assertEqual(s["end_state"], "interrupted")
        self.assertEqual(s["last_prompt"], "go")

    def test_context_limit_error(self):
        lines = [
            {"type": "user", "sessionId": "s", "message": {"role": "user", "content": "go"}},
            {"type": "assistant", "sessionId": "s", "isApiErrorMessage": True,
             "error": "invalid_request", "message": {"role": "assistant", "content": [
                 {"type": "text", "text": "API Error: Prompt is too long"}]}},
        ]
        self.assertEqual(self._parse_lines(lines, "s.jsonl")["end_state"], "context_limit")

    def _parse_lines(self, lines, name):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / name
            path.write_text("\n".join(json.dumps(x) for x in lines), encoding="utf-8")
            return transcripts.parse_transcript(path, root=ROOT)


class CodexTest(unittest.TestCase):
    def test_current_rollout(self):
        s = parse("codex_rollout.jsonl")
        self.assertEqual(s["format"], "codex")
        self.assertEqual(s["git_commit"], "BASECOMMIT")
        self.assertEqual(s["model"], "gpt-5-codex")
        self.assertEqual(s["first_prompt"], "Add rate limiting to the API client")
        self.assertEqual(s["stats"]["user_prompts"], 1)   # environment context skipped
        self.assertEqual(s["todo_source"], "update_plan")
        self.assertEqual([t["status"] for t in s["todos"]],
                         ["completed", "in_progress", "pending"])
        self.assertEqual(set(s["files_edited"]), {"src/client.py", "src/bucket.py", "README.md"})
        self.assertEqual(s["end_state"], "rate_limited")
        self.assertEqual(s["last_agent_message"], "Token bucket added; tests next.")

    def test_legacy_rollout(self):
        s = parse("codex_legacy.jsonl")
        self.assertEqual(s["format"], "codex")
        self.assertEqual(s["session_id"], "legacy-0001")
        self.assertEqual(s["files_edited"], ["lib/foo.py", "lib/bar.py"])
        self.assertEqual(s["end_state"], "turn_complete")

    def test_exhausted_usage_window_without_error_event(self):
        lines = [l for l in (FIXTURES / "codex_rollout.jsonl").read_text().splitlines()
                 if '"type": "error"' not in l and '"agent_message"' not in l
                 and '"output_text"' not in l]
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rollout-x.jsonl"
            path.write_text("\n".join(lines), encoding="utf-8")
            s = transcripts.parse_transcript(path, root=ROOT)
        self.assertEqual(s["end_state"], "rate_limited")
        self.assertIn("usage limit", s["end_detail"])

    def test_typescript_era_json_document(self):
        import tempfile
        doc = {"session": {"id": "ts-1", "timestamp": "2025-04-01T00:00:00Z"},
               "items": [{"type": "message", "role": "user",
                          "content": [{"type": "input_text", "text": "hello"}]}]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rollout-old.json"
            path.write_text(json.dumps(doc), encoding="utf-8")
            s = transcripts.parse_transcript(path)
        self.assertEqual((s["session_id"], s["first_prompt"]), ("ts-1", "hello"))


class DetectAndHelpersTest(unittest.TestCase):
    def test_detect_format(self):
        self.assertEqual(transcripts.detect_format(FIXTURES / "claude_code_session.jsonl"),
                         "claude-code")
        self.assertEqual(transcripts.detect_format(FIXTURES / "codex_rollout.jsonl"), "codex")
        self.assertEqual(transcripts.detect_format(FIXTURES / "codex_legacy.jsonl"), "codex")

    def test_unknown_file_raises(self):
        with self.assertRaises(transcripts.TranscriptError):
            transcripts.parse_transcript(FIXTURES / "does-not-exist.jsonl")
        with self.assertRaises(transcripts.TranscriptError):
            transcripts.parse_transcript(Path(__file__))

    def test_redaction(self):
        # built at runtime so no credential-shaped literal sits in the repo
        text = ("key sk-" + "proj-" + "x" * 30 + " and ghp_" + "a" * 36
                + " and AKIA" + "ABCDEFGHIJKLMNOP")
        cleaned = common.redact(text)
        self.assertNotIn("sk-proj", cleaned)
        self.assertNotIn("ghp_", cleaned)
        self.assertNotIn("AKIA", cleaned)

    def test_paths_outside_the_repo_stay_absolute(self):
        self.assertEqual(common.rel_path("/work/demo/src/a.py", ROOT), "src/a.py")
        self.assertEqual(common.rel_path("src/a.py", ROOT, "/work/demo"), "src/a.py")
        self.assertEqual(common.rel_path("/etc/hosts", ROOT), "/etc/hosts")

    def test_error_classification(self):
        self.assertEqual(common.classify_api_error("rate_limit", ""), "rate_limited")
        self.assertEqual(common.classify_api_error(None, "429 Too Many Requests"), "rate_limited")
        self.assertEqual(common.classify_api_error(None, "Prompt is too long"), "context_limit")
        self.assertEqual(common.classify_api_error("server_error", "Overloaded"), "api_error")


class FindLatestTest(RepoTestCase):
    def test_claude_project_dir_and_subdirectories(self):
        self.assertIsNone(transcripts.find_latest("claude", self.root))
        path = self.claude_transcript()
        self.assertEqual(transcripts.find_latest("claude", self.root), path)

    def test_claude_sibling_project_with_a_prefix_name_is_ignored(self):
        sibling = self.tmp / "repo-other"
        sibling.mkdir()
        folder = self.claude_home / "projects" / transcripts.encode_claude_project(str(sibling))
        dest = folder / "s.jsonl"
        dest.parent.mkdir(parents=True)
        dest.write_text(json.dumps({"type": "user", "sessionId": "x", "cwd": str(sibling),
                                    "message": {"role": "user", "content": "hi"}}) + "\n",
                        encoding="utf-8")
        self.assertIsNone(transcripts.find_latest("claude", self.root))

    def test_codex_matches_on_session_cwd(self):
        self.assertIsNone(transcripts.find_latest("codex", self.root))
        path = self.codex_rollout()
        self.assertEqual(transcripts.find_latest("codex", self.root), path)
        other = self.tmp / "unrelated"
        other.mkdir()
        self.assertIsNone(transcripts.find_latest("codex", other))

    def test_resolve_errors_name_the_agent_home(self):
        with self.assertRaises(transcripts.TranscriptError) as ctx:
            transcripts.resolve_transcript("claude", self.root)
        self.assertIn(str(self.claude_home), str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
