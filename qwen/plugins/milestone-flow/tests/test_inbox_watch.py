import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "inbox_watch.py"
sys.path.insert(0, str(SCRIPT.parent))

import inbox_watch as iw  # noqa: E402


class AddedLinesTest(unittest.TestCase):
    def test_inserted_lines(self):
        self.assertEqual(iw.added_lines("- a\n", "- a\n- b\n"), ["- b"])

    def test_changed_line(self):
        self.assertEqual(iw.added_lines("- a\n- b\n", "- a\n- B\n"), ["- B"])

    def test_deletion_only(self):
        self.assertEqual(iw.added_lines("- a\n- b\n", "- a\n"), [])

    def test_blank_lines_ignored(self):
        self.assertEqual(iw.added_lines("- a\n", "- a\n\n- b\n"), ["- b"])


class HookTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.root = base / "project"
        self.data = base / "data"
        self.root.mkdir()
        self.inbox = self.root / "INBOX.md"

    def tearDown(self):
        self.tmp.cleanup()

    def adopt_method(self, inbox="# Inbox\n"):
        (self.root / "ROADMAP.md").write_text("# P\n")
        (self.root / ".agent" / "milestones").mkdir(parents=True)
        self.inbox.write_text(inbox)

    def event(self, name, session="s1", **fields):
        return {"hook_event_name": name, "session_id": session, "cwd": str(self.root), **fields}

    def start(self, session="s1"):
        return iw.on_session_start(self.event("SessionStart", session), self.root, self.data)

    def tool(self, session="s1", tool_name="run_shell_command", tool_input=None, **fields):
        event = self.event("PostToolUse", session, tool_name=tool_name,
                           tool_input=tool_input or {"command": "ls"}, **fields)
        return iw.on_post_tool_use(event, self.root, self.data)

    @staticmethod
    def text(output):
        return output["hookSpecificOutput"]["additionalContext"]

    def test_silent_outside_method_projects(self):
        self.inbox.write_text("# Inbox\n")
        self.assertIsNone(self.start())
        self.inbox.write_text("# Inbox\n- new\n")
        self.assertIsNone(self.tool())

    def test_session_start_points_to_contract(self):
        self.adopt_method()
        output = self.start()
        self.assertEqual(output["hookSpecificOutput"]["hookEventName"], "SessionStart")
        self.assertIn("milestone-flow:layout", self.text(output))
        self.assertIn("milestone-flow:guide", self.text(output))
        self.assertNotIn("INBOX.md changed", self.text(output))
        self.assertNotIn("notes/", self.text(output))

    def test_session_start_asks_for_findings_as_they_land(self):
        self.adopt_method()
        text = self.text(self.start())
        for place in (".agent/decisions.md", "INBOX.md", "roadmap", "Log", "`wrap`"):
            self.assertIn(place, text)
        self.assertNotIn("how something works", text)  # only where the project has notes

    def test_session_start_names_project_notes(self):
        self.adopt_method()
        (self.root / "notes").mkdir()
        (self.root / "notes" / "index.md").write_text("# P\n")
        text = self.text(self.start())
        self.assertIn("milestone-flow:notes", text)
        self.assertIn("learn how something works", text)

    def test_reports_user_edit_once(self):
        self.adopt_method()
        self.start()
        self.assertIsNone(self.tool())
        self.inbox.write_text("# Inbox\n- ! use sqlite\n")
        output = self.tool()
        self.assertEqual(output["hookSpecificOutput"]["hookEventName"], "PostToolUse")
        self.assertIn("- ! use sqlite", self.text(output))
        self.assertIsNone(self.tool())

    def test_own_edit_is_not_reported(self):
        self.adopt_method()
        self.start()
        self.inbox.write_text("# Inbox\n- written by Qwen\n")
        self.assertIsNone(self.tool(tool_name="edit", tool_input={"file_path": str(self.inbox)}))
        self.assertIsNone(self.tool())

    def test_reading_inbox_counts_as_seen(self):
        self.adopt_method()
        self.start()
        self.inbox.write_text("# Inbox\n- new\n")
        self.assertIsNone(self.tool(tool_name="read_file", tool_input={"file_path": "INBOX.md"}))

    def test_bash_touching_inbox_counts_as_seen(self):
        self.adopt_method()
        self.start()
        self.inbox.write_text("# Inbox\n- new\n")
        self.assertIsNone(self.tool(tool_input={"command": "cat INBOX.md"}))

    def test_subagent_leaves_news_for_main_thread(self):
        self.adopt_method()
        self.start()
        self.inbox.write_text("# Inbox\n- new\n")
        self.assertIsNone(self.tool(agent_id="a1"))  # a review subagent: no runner marker, no news
        self.assertIn("- new", self.text(self.tool()))

    def runner_event(self, name, agent_type="runner"):
        event = self.event(name, agent_id="a2", agent_type=agent_type)
        handler = iw.on_subagent_start if name == "SubagentStart" else iw.on_subagent_stop
        return handler(event, self.root, self.data)

    def test_milestone_runner_gets_the_news_once(self):
        self.adopt_method()
        self.start()
        self.runner_event("SubagentStart")
        self.inbox.write_text("# Inbox\n- new\n")
        # 0.x PostToolUse carries agent_id only: the SubagentStart marker names the runner
        self.assertIn("- new", self.text(self.tool(agent_id="a2")))
        self.assertIsNone(self.tool())  # the main thread isn't told again

    def test_main_thread_leaves_the_news_to_a_working_runner(self):
        self.adopt_method()
        self.start()
        self.runner_event("SubagentStart", agent_type="plugin:milestone-flow:runner")
        self.inbox.write_text("# Inbox\n- ! use sqlite\n")
        self.assertIsNone(self.tool())  # e.g. the main thread passing a message on
        self.assertIn("- ! use sqlite", self.text(self.tool(agent_id="a2")))

    def test_main_thread_is_told_again_once_the_runner_stops(self):
        self.adopt_method()
        self.start()
        self.runner_event("SubagentStart")
        self.runner_event("SubagentStop")
        self.inbox.write_text("# Inbox\n- new\n")
        self.assertIn("- new", self.text(self.tool()))

    def test_runner_that_never_stopped_is_forgotten(self):
        self.adopt_method()
        self.start()
        self.runner_event("SubagentStart")
        for marker in (self.data / "runners").glob("*"):
            old = time.time() - iw.RUNNER_TTL_SECONDS - 60
            os.utime(marker, (old, old))
        self.inbox.write_text("# Inbox\n- new\n")
        self.assertIn("- new", self.text(self.tool()))

    def test_other_agents_named_runner_get_nothing(self):
        self.adopt_method()
        self.start()
        # plain `runner` is the milestone runner now; a lookalike type is not one
        self.runner_event("SubagentStart", agent_type="runner-up")
        self.inbox.write_text("# Inbox\n- new\n")
        self.assertIsNone(self.tool(agent_id="a3"))  # no runner marker for it: no news
        self.assertIn("- new", self.text(self.tool()))

    def test_first_tool_call_without_session_start_sets_baseline(self):
        self.adopt_method(inbox="# Inbox\n- old\n")
        self.assertIsNone(self.tool())
        self.inbox.write_text("# Inbox\n- old\n- new\n")
        self.assertIn("- new", self.text(self.tool()))

    def test_session_start_reports_change_since_last_seen(self):
        self.adopt_method()
        self.start()
        self.tool()
        self.inbox.write_text("# Inbox\n- written during compaction\n")
        self.assertIn("- written during compaction", self.text(self.start()))

    def test_sessions_are_independent(self):
        self.adopt_method()
        self.start("s1")
        self.start("s2")
        self.inbox.write_text("# Inbox\n- new\n")
        self.assertIsNotNone(self.tool("s1"))
        self.assertIsNotNone(self.tool("s2"))

    def test_long_change_is_truncated(self):
        self.adopt_method()
        self.start()
        self.inbox.write_text("# Inbox\n" + "".join(f"- n{i}\n" for i in range(40)))
        text = self.text(self.tool())
        self.assertIn("- n29", text)
        self.assertNotIn("- n30", text)
        self.assertIn("10 more lines", text)


class ProjectRootTest(unittest.TestCase):
    def test_a_worktree_belongs_to_its_project(self):
        project = Path("/p/typer")
        self.assertEqual(iw.project_root(project / ".qwen" / "worktrees" / "ahead-M7"), project)
        self.assertEqual(iw.project_root(project / ".qwen" / "worktrees" / "ahead-M7" / "src"), project)
        self.assertEqual(iw.project_root(project), project)


class ScriptTest(unittest.TestCase):
    """Runs the script as Qwen Code does: JSON on stdin, env vars set."""

    def test_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, data = Path(tmp, "project"), Path(tmp, "data")
            (root / ".agent" / "milestones").mkdir(parents=True)
            (root / "ROADMAP.md").write_text("# P\n")
            (root / "INBOX.md").write_text("# Inbox\n")
            env = {**os.environ, "CLAUDE_PROJECT_DIR": str(root),
                   "CLAUDE_PLUGIN_DATA": str(data)}

            def run(event):
                done = subprocess.run([sys.executable, str(SCRIPT)], input=json.dumps(event),
                                      capture_output=True, text=True, env=env, check=True)
                return json.loads(done.stdout) if done.stdout else None

            base = {"session_id": "s", "cwd": str(root)}
            start = run({**base, "hook_event_name": "SessionStart", "source": "startup"})
            self.assertIn("milestone-flow:layout", start["hookSpecificOutput"]["additionalContext"])
            (root / "INBOX.md").write_text("# Inbox\n- hello\n")
            post = run({**base, "hook_event_name": "PostToolUse", "tool_name": "run_shell_command",
                        "tool_input": {"command": "ls"}})
            self.assertIn("- hello", post["hookSpecificOutput"]["additionalContext"])

    def test_ignores_garbage_and_other_events(self):
        for stdin in ("not json", json.dumps({"hook_event_name": "Stop"})):
            done = subprocess.run([sys.executable, str(SCRIPT)], input=stdin,
                                  capture_output=True, text=True, check=True)
            self.assertEqual(done.stdout, "")


if __name__ == "__main__":
    unittest.main()
