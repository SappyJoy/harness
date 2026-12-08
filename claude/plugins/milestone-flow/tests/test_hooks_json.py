import json
import unittest
from pathlib import Path

HOOKS = json.loads((Path(__file__).resolve().parents[1] / "hooks" / "hooks.json").read_text())["hooks"]


def entries(event, script):
    return [h for g in HOOKS[event] for h in g["hooks"] if script in " ".join(h["args"])]


class GuardHooksFailClosedTest(unittest.TestCase):
    """A hook that crashes must refuse the action, not let it through."""

    def test_brief_gate_blocks_when_it_crashes(self):
        found = entries("PreToolUse", "brief_gate.py")
        self.assertTrue(found)
        for h in found:
            self.assertEqual(h.get("onFailure"), "block")

    def test_runner_done_check_blocks_when_it_crashes(self):
        found = entries("SubagentStop", "runner_stop.py")
        self.assertTrue(found)
        for h in found:
            self.assertEqual(h.get("onFailure"), "block")

    def test_the_evaluator_pass_check_blocks_when_it_crashes(self):
        found = entries("SubagentStop", "evaluator_stop.py")
        self.assertTrue(found)
        for h in found:
            self.assertEqual(h.get("onFailure"), "block")

    def test_both_checks_refuse_a_hand_back_before_it_is_delivered(self):
        [group] = [g for g in HOOKS["PreToolUse"] if g.get("matcher") == "^SubagentHandback$"]
        scripts = [" ".join(h["args"]).rsplit("/", 1)[-1] for h in group["hooks"]]
        self.assertEqual(scripts, ["runner_stop.py", "evaluator_stop.py"])
        for h in group["hooks"]:
            self.assertEqual(h.get("onFailure"), "block")

    def test_the_users_own_stop_has_no_runner_check(self):
        self.assertEqual(entries("Stop", "runner_stop.py"), [])
        self.assertEqual(entries("Stop", "evaluator_stop.py"), [])


class WaitsHookNeverHoldsASessionTest(unittest.TestCase):
    """waits.py runs on the user's own events: in the background, and a crash lets everything through."""

    EVENTS = ("PermissionRequest", "PreToolUse", "Notification", "PostToolUse", "PostToolUseFailure",
              "Stop", "UserPromptSubmit", "SessionEnd")

    def test_every_entry_is_async_and_fails_open(self):
        for event in self.EVENTS:
            found = entries(event, "waits.py")
            self.assertEqual(len(found), 1, event)
            self.assertIs(found[0].get("async"), True, event)
            self.assertNotIn("onFailure", found[0], event)

    def test_the_question_hook_matches_only_ask_user_question(self):
        [group] = [g for g in HOOKS["PreToolUse"] if any("waits.py" in " ".join(h["args"]) for h in g["hooks"])]
        self.assertEqual(group["matcher"], "^AskUserQuestion$")


class CeilingHookTest(unittest.TestCase):
    """ceiling.py tells a runner in its context, so it runs in the foreground, and a crash lets the call through."""

    def test_one_foreground_entry_on_post_tool_use_that_fails_open(self):
        [found] = entries("PostToolUse", "ceiling.py")
        self.assertNotIn("async", found)
        self.assertNotIn("onFailure", found)


if __name__ == "__main__":
    unittest.main()
