import importlib.util
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "plugins/milestone-flow/hooks/inbox_watch.py"
SPEC = importlib.util.spec_from_file_location("inbox_watch", SCRIPT)
WATCH = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(WATCH)


class InboxWatchTests(unittest.TestCase):
    def test_delivers_external_edit_once_from_project_subdirectory(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / ".agent/milestones").mkdir(parents=True)
            (root / "src").mkdir()
            (root / "ROADMAP.md").write_text("# Example\n")
            inbox = root / "INBOX.md"
            inbox.write_text("# Inbox\n\n## Notes\n")
            data = root / "data"
            event = {"cwd": str(root / "src"), "session_id": "one",
                     "hook_event_name": "SessionStart"}
            self.assertIn("milestone-flow", WATCH.handle(event, data)["hookSpecificOutput"]["additionalContext"])

            inbox.write_text(inbox.read_text() + "- ! Please check the login flow\n")
            event.update(hook_event_name="PostToolUse", tool_input={"command": "make test"})
            note = WATCH.handle(event, data)["hookSpecificOutput"]["additionalContext"]
            self.assertIn("Please check the login flow", note)
            self.assertIsNone(WATCH.handle(event, data))

    def test_does_not_echo_codex_own_inbox_edit(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / ".agent/milestones").mkdir(parents=True)
            (root / "ROADMAP.md").write_text("# Example\n")
            inbox = root / "INBOX.md"
            inbox.write_text("# Inbox\n")
            data = root / "data"
            event = {"cwd": str(root), "session_id": "one", "hook_event_name": "SessionStart"}
            WATCH.handle(event, data)
            inbox.write_text("# Inbox\n- Codex idea\n")
            event.update(hook_event_name="PostToolUse", tool_input={"command": "cat INBOX.md"})
            self.assertIsNone(WATCH.handle(event, data))


if __name__ == "__main__":
    unittest.main()
