import json
import subprocess
import sys
import unittest
from pathlib import Path


HOOK = Path(__file__).resolve().parents[1] / "plugins/coding-principles/hooks/session_start.py"


class CodingHookTests(unittest.TestCase):
    def test_supplies_rules_at_session_start(self):
        run = subprocess.run([sys.executable, str(HOOK)],
                             input=json.dumps({"hook_event_name": "SessionStart"}),
                             capture_output=True, text=True, check=True)
        note = json.loads(run.stdout)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("Keep modules small", note)
        self.assertIn("least code", note)

    def test_other_events_are_silent(self):
        run = subprocess.run([sys.executable, str(HOOK)],
                             input=json.dumps({"hook_event_name": "PreToolUse"}),
                             capture_output=True, text=True, check=True)
        self.assertEqual(run.stdout, "")
