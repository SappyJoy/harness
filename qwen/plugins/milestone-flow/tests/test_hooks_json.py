import json
import unittest
from pathlib import Path

HOOKS = json.loads((Path(__file__).resolve().parents[1] / "hooks" / "hooks.json").read_text())["hooks"]


def entries(event, script):
    return [h for g in HOOKS[event] for h in g["hooks"] if script in h["command"]]


class GuardHooksFailClosedTest(unittest.TestCase):
    """A hook that crashes must refuse the action, not let it through. 0.x has no
    onFailure: the guard commands end in `|| exit 2`, and exit 2 blocks."""

    def test_brief_gate_blocks_when_it_crashes(self):
        found = entries("PreToolUse", "brief_gate.py")
        self.assertTrue(found)
        for h in found:
            self.assertTrue(h["command"].endswith("|| exit 2"), h["command"])

    def test_runner_done_check_blocks_when_it_crashes(self):
        found = entries("SubagentStop", "runner_stop.py")
        self.assertTrue(found)
        for h in found:
            self.assertTrue(h["command"].endswith("|| exit 2"), h["command"])

    def test_the_evaluator_pass_check_blocks_when_it_crashes(self):
        found = entries("SubagentStop", "evaluator_stop.py")
        self.assertTrue(found)
        for h in found:
            self.assertTrue(h["command"].endswith("|| exit 2"), h["command"])

    def test_both_checks_refuse_a_hand_back_before_it_is_delivered(self):
        [group] = [g for g in HOOKS["PreToolUse"] if g.get("matcher") == "^SubagentHandback$"]
        scripts = [h["command"].rsplit("/", 1)[-1].split('"')[0] for h in group["hooks"]]
        self.assertEqual(scripts, ["runner_stop.py", "evaluator_stop.py"])
        for h in group["hooks"]:
            self.assertTrue(h["command"].endswith("|| exit 2"), h["command"])

    def test_the_users_own_stop_has_no_runner_check(self):
        self.assertEqual(entries("Stop", "runner_stop.py"), [])
        self.assertEqual(entries("Stop", "evaluator_stop.py"), [])

    def test_commands_are_single_strings_with_the_plugin_root(self):
        # 0.x ignores Claude's args arrays: the whole command is one shell string
        for groups in HOOKS.values():
            for g in groups:
                for h in g["hooks"]:
                    self.assertNotIn("args", h)
                    self.assertIn("${CLAUDE_PLUGIN_ROOT}/scripts/", h["command"])


class WaitsHookNeverHoldsASessionTest(unittest.TestCase):
    """waits.py runs on the user's own events: in the background, and a crash lets everything through."""

    EVENTS = ("PermissionRequest", "PreToolUse", "PostToolUse", "PostToolUseFailure",
              "Stop", "UserPromptSubmit", "SessionEnd")

    def test_every_entry_is_async_and_fails_open(self):
        for event in self.EVENTS:
            found = entries(event, "waits.py")
            self.assertEqual(len(found), 1, event)
            self.assertIs(found[0].get("async"), True, event)
            self.assertNotIn("onFailure", found[0], event)
            self.assertFalse(found[0]["command"].endswith("|| exit 2"), event)

    def test_the_question_hook_matches_only_ask_user_question(self):
        [group] = [g for g in HOOKS["PreToolUse"] if any("waits.py" in h["command"] for h in g["hooks"])]
        self.assertEqual(group["matcher"], "^(ask_user_question|AskUserQuestion)$")

    def test_no_notification_hook(self):
        # 0.x notifies permission_prompt / idle_prompt / auth_success: no question type,
        # and the other two are already waits of the PermissionRequest and Stop hooks
        self.assertNotIn("Notification", HOOKS)


class CeilingHookTest(unittest.TestCase):
    """ceiling.py tells a runner in its context, so it runs in the foreground, and a crash lets the call through."""

    def test_one_foreground_entry_on_post_tool_use_that_fails_open(self):
        [found] = entries("PostToolUse", "ceiling.py")
        self.assertNotIn("async", found)
        self.assertNotIn("onFailure", found)
        self.assertFalse(found["command"].endswith("|| exit 2"))


class RunnerMatchersTest(unittest.TestCase):
    """0.x names extension agents plainly (runner, evaluator); the matchers also accept
    the qualified Claude/preview spelling."""

    def test_subagent_hooks_match_the_plain_names(self):
        for event in ("SubagentStart", "SubagentStop"):
            matchers = [g.get("matcher") for g in HOOKS[event]]
            self.assertIn("runner$", matchers)
        self.assertIn("evaluator$", [g.get("matcher") for g in HOOKS["SubagentStop"]])


if __name__ == "__main__":
    unittest.main()