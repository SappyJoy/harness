import json
import unittest
from pathlib import Path

HOOKS = json.loads((Path(__file__).resolve().parents[1] / "hooks" / "hooks.json").read_text())["hooks"]


def entries(event, script):
    return [(g.get("matcher"), h) for g in HOOKS[event] for h in g["hooks"] if script in h["command"]]


class HooksTest(unittest.TestCase):
    def test_the_note_at_every_session_start_and_each_runners(self):
        self.assertEqual([m for m, _ in entries("SessionStart", "note.py")], [None])
        # 0.x names extension agents plainly (runner); the ported milestone-flow convention
        self.assertEqual([m for m, _ in entries("SubagentStart", "note.py")], ["runner$"])

    def test_the_copy_guard_sees_every_shell_call_and_a_crash_lets_it_through(self):
        [(matcher, hook)] = entries("PreToolUse", "guard.py")
        self.assertEqual(matcher, "^(run_shell_command|Bash)$")
        self.assertNotIn("onFailure", hook)
        self.assertNotIn("async", hook)
        # the guard fails open by design (M94): a crash must not stop every shell call
        self.assertFalse(hook["command"].endswith("|| exit 2"))

    def test_commands_are_single_strings_with_the_plugin_root(self):
        # 0.x ignores Claude's args arrays: the whole command is one shell string
        for groups in HOOKS.values():
            for g in groups:
                for h in g["hooks"]:
                    self.assertNotIn("args", h)
                    self.assertIn("${CLAUDE_PLUGIN_ROOT}/scripts/", h["command"])


if __name__ == "__main__":
    unittest.main()