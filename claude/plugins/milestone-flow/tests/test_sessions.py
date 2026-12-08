import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import sessions  # noqa: E402


def line(**entry) -> str:
    return json.dumps(entry) + "\n"


def user(text, cwd, ts="2026-10-01T10:00:00Z"):
    return line(type="user", cwd=cwd, timestamp=ts, message={"role": "user", "content": text})


def claude(blocks, ts="2026-10-01T10:00:05Z"):
    return line(type="assistant", timestamp=ts, message={"role": "assistant", "content": blocks})


class SessionsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        (self.home / ".claude" / "projects" / "p").mkdir(parents=True)
        self.cache = self.home / "cache"

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, sid, *lines, folder="p"):
        path = self.home / ".claude" / "projects" / folder
        path.mkdir(exist_ok=True)
        with (path / f"{sid}.jsonl").open("a") as f:
            f.write("".join(lines))

    def run_index(self):
        return sessions.sessions(self.home, self.cache)

    def test_custom_title_beats_ai_title_and_the_accounts_share_one_folder(self):
        self.write("a", user("fix the bug", "/home/x/proj"), line(type="ai-title", aiTitle="Bug fix"))
        self.write("b", user("hello", "/home/x/proj"), line(type="ai-title", aiTitle="Greeting"),
                   line(type="custom-title", customTitle="mine"), line(type="continued-in", continuedInSessionId="a"))
        found = {s["id"]: s for s in self.run_index()}
        self.assertEqual(sorted(found), ["a", "b"])  # each file once
        self.assertEqual(found["a"]["title"], "Bug fix")
        self.assertEqual(found["b"]["title"], "mine")
        self.assertEqual(found["a"]["project"], "proj")

    def test_title_falls_back_to_the_first_prompt_and_newest_comes_first(self):
        self.write("old", user("old one", "/w", "2026-09-01T10:00:00Z"))
        self.write("new", user("new one", "/w", "2026-10-01T10:00:00Z"))
        found = self.run_index()
        self.assertEqual([s["id"] for s in found], ["new", "old"])
        self.assertEqual(found[0]["title"], "new one")

    def test_left_out(self):
        self.write("trial", user("hi", str(self.home / ".cache/milestone-flow/t")))
        self.write("job", user("hi", str(self.home / ".claude/jobs/j/tmp")))
        self.write("tmp", user("hi", "/tmp/claude-1000/x/scratchpad"))
        self.write("empty", line(type="ai-title", aiTitle="nothing"), user("<command-name>/clear</command-name>", "/w"))
        self.write("sub", user("hi", "/w"), folder="p/sub")  # a deeper folder: subagents
        (self.home / ".claude/projects/p/s").mkdir()
        (self.home / ".claude/projects/p/s/agent.jsonl").write_text(user("hi", "/w"))
        self.write("kept", user("real", "/w"))
        self.assertEqual([s["id"] for s in self.run_index()], ["kept"])

    def test_text_copy_is_markdown_of_the_conversation_and_tool_runs_only(self):
        tool_result = line(type="user", message={"role": "user", "content": [{"type": "tool_result", "content": "OUTPUT"}]})
        self.write(
            "a",
            user("question\nsecond line", "/w"),
            claude([{"type": "tool_use", "name": "Grep", "input": {}}]),
            claude([{"type": "thinking", "thinking": "secret"}, {"type": "text", "text": "## Plan\nanswer"},
                    {"type": "tool_use", "name": "Bash", "input": {"command": "ls"}}]),
            tool_result,
            claude([{"type": "tool_use", "name": "Bash", "input": {}}]),
            claude([{"type": "tool_use", "name": "Read", "input": {}}]),
            claude([{"type": "text", "text": "done"}]),
            user("next", "/w"),
        )
        text = Path(self.run_index()[0]["text"]).read_text()
        self.assertRegex(text, r"^# ❯ You · \d{4}-\d\d-\d\d \d\d:\d\d\n\nquestion\nsecond line\n")
        self.assertIn("# ● Claude\n\n*⚙ Grep*\n\n## Plan\nanswer\n\n*⚙ Bash ×2 · Read*\n\ndone\n", text)
        self.assertEqual(text.count("# ● Claude"), 1)  # one heading for the whole reply
        self.assertEqual(text.count("# ❯ You"), 2)
        self.assertNotIn("secret", text)
        self.assertNotIn("OUTPUT", text)

    def test_a_grown_file_is_read_from_its_offset_and_a_half_line_waits(self):
        self.write("a", user("first", "/w"))
        self.run_index()
        self.write("a", claude([{"type": "text", "text": "later"}], "2026-10-02T10:00:00Z"))
        self.write("a", '{"type":"user","message":{"cont')  # being written
        found = self.run_index()[0]
        self.assertEqual(Path(found["text"]).read_text().count("first"), 1)
        self.assertIn("# ● Claude\n\nlater", Path(found["text"]).read_text())
        self.write("a", 'ent":"third"},"timestamp":"2026-10-03T10:00:00Z"}\n')
        self.assertIn("\n\nthird\n", Path(self.run_index()[0]["text"]).read_text())

    def test_a_copy_in_an_older_format_is_written_again(self):
        self.write("a", user("first", "/w"))
        found = self.run_index()[0]
        index = json.loads((self.cache / "index.json").read_text())
        del index["a"]["format"]
        (self.cache / "index.json").write_text(json.dumps(index))
        Path(found["text"]).write_text("You: first\n")
        self.assertTrue(Path(self.run_index()[0]["text"]).read_text().startswith("# ❯ You"))

    def test_account_comes_from_history_else_dot_claude(self):
        self.write("default", user("hi", "/w"))
        self.write("other", user("hi", "/w"))
        (self.home / ".claude-extra" / "projects").mkdir(parents=True)
        (self.home / ".claude-extra" / "history.jsonl").write_text(line(sessionId="default", display="hi"))
        found = {s["id"]: s["config_dir"] for s in self.run_index()}
        self.assertEqual(found["default"], str(self.home / ".claude-extra"))
        self.assertEqual(found["other"], str(self.home / ".claude"))

    def test_worktree_sessions_belong_to_their_repo(self):
        self.write("a", user("hi", "/home/x/repo/.claude/worktrees/ahead-M7"))
        self.assertEqual(self.run_index()[0]["project"], "repo")


if __name__ == "__main__":
    unittest.main()
