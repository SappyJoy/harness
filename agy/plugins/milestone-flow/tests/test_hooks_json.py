import json
import unittest
from pathlib import Path

HOOKS = json.loads((Path(__file__).resolve().parents[1] / "hooks.json").read_text())


class HooksTest(unittest.TestCase):
    def test_inbox_watch_wired_to_session_start_and_pre_invocation_without_post_tool_use(self):
        inbox = HOOKS["milestone-flow-inbox"]
        self.assertIn("inbox_watch.py", inbox["SessionStart"][0]["command"])
        self.assertIn("inbox_watch.py", inbox["PreInvocation"][0]["command"])
        self.assertNotIn("PostToolUse", inbox)
        for name, cfg in HOOKS.items():
            self.assertNotIn("PostToolUse", cfg, f"unexpected PostToolUse hook in {name}")

    def test_command_guard_matches_run_command(self):
        groups = HOOKS["milestone-flow-command-guard"]["PreToolUse"]
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["matcher"], "run_command")
        self.assertIn("command_guard.py", groups[0]["hooks"][0]["command"])

    def test_heavy_hint_runs_at_session_start(self):
        handlers = HOOKS["milestone-flow-heavy-hint"]["SessionStart"]
        self.assertEqual(len(handlers), 1)
        self.assertIn("heavy_hint.py", handlers[0]["command"])

    def test_brief_gate_matches_write_and_edit(self):
        groups = HOOKS["milestone-flow-brief-gate"]["PreToolUse"]
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["matcher"], "write_file|edit_file")
        self.assertIn("brief_gate.py", groups[0]["hooks"][0]["command"])

    def test_orchestrator_guard_matches_write_and_edit(self):
        groups = HOOKS["milestone-flow-orchestrator-guard"]["PreToolUse"]
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["matcher"], "write_file|edit_file")
        self.assertIn("orchestrator_guard.py", groups[0]["hooks"][0]["command"])

    def test_context_budget_hook_is_not_registered(self):
        self.assertNotIn("milestone-flow-context-budget", HOOKS)

    def test_startup_runs_model_profile_hook_at_session_start(self):
        handlers = HOOKS["milestone-flow-startup"]["SessionStart"]
        self.assertEqual(len(handlers), 1)
        self.assertIn("model_profile.py hook", handlers[0]["command"])


if __name__ == "__main__":
    unittest.main()
