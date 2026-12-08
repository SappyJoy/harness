import json
import unittest
from pathlib import Path

HOOKS = json.loads((Path(__file__).resolve().parents[1] / "hooks" / "hooks.json").read_text())["hooks"]


def entries(event, script):
    return [(g.get("matcher"), h) for g in HOOKS[event] for h in g["hooks"] if script in " ".join(h["args"])]


class HooksTest(unittest.TestCase):
    def test_the_note_at_every_session_start_and_each_runners(self):
        self.assertEqual([m for m, _ in entries("SessionStart", "note.py")], [None])
        self.assertEqual([m for m, _ in entries("SubagentStart", "note.py")], ["milestone-flow:runner$"])

    def test_the_copy_guard_sees_every_bash_call_and_a_crash_lets_it_through(self):
        [(matcher, hook)] = entries("PreToolUse", "guard.py")
        self.assertEqual(matcher, "^Bash$")
        self.assertNotIn("onFailure", hook)
        self.assertNotIn("async", hook)


if __name__ == "__main__":
    unittest.main()
