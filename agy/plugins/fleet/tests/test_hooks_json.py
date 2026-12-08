import json
import unittest
from pathlib import Path

HOOKS = json.loads((Path(__file__).resolve().parents[1] / "hooks.json").read_text())


class HooksTest(unittest.TestCase):
    def test_the_note_runs_at_session_start(self):
        handlers = HOOKS["fleet-note"]["SessionStart"]
        self.assertEqual(len(handlers), 1)
        self.assertIn("note.py", handlers[0]["command"])

    def test_the_copy_guard_matches_run_command(self):
        groups = HOOKS["fleet-copy-guard"]["PreToolUse"]
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["matcher"], "run_command")
        self.assertIn("guard.py", groups[0]["hooks"][0]["command"])


if __name__ == "__main__":
    unittest.main()
