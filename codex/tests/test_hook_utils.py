import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "plugins/milestone-flow/hooks/hook_utils.py"
SPEC = importlib.util.spec_from_file_location("hook_utils", SCRIPT)
UTILS = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(UTILS)


class HookUtilsTests(unittest.TestCase):
    def test_project_root_and_find_project_root_unwrap_worktree(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = Path(folder) / "repo"
            (repo / ".agent/milestones").mkdir(parents=True)
            (repo / "ROADMAP.md").write_text("# Repo\n", encoding="utf-8")
            wt_root = repo / ".agents/worktrees/track-a"
            (wt_root / ".agent/milestones").mkdir(parents=True)
            (wt_root / "ROADMAP.md").write_text("# Repo\n", encoding="utf-8")
            wt_sub = wt_root / "pkg/sub"
            wt_sub.mkdir(parents=True)

            self.assertEqual(UTILS.project_root(wt_root), repo.resolve())
            self.assertEqual(UTILS.project_root(wt_sub), repo.resolve())
            self.assertEqual(UTILS.find_project_root(wt_root), repo.resolve())
            self.assertEqual(UTILS.find_project_root(wt_sub), repo.resolve())
            self.assertTrue(UTILS.is_track_worktree(wt_root))
            self.assertTrue(UTILS.is_track_worktree(wt_sub))
            self.assertFalse(UTILS.is_track_worktree(repo))
            self.assertTrue(UTILS.uses_method(repo))

    def test_subagent_detection_uses_codex_agent_fields(self):
        root_ev = {"hook_event_name": "PreToolUse", "session_id": "s1"}
        self.assertFalse(UTILS.is_subagent(root_ev, env={}))
        self.assertIsNone(UTILS.subagent_type(root_ev, env={}))

        child_ev = {
            "hook_event_name": "PreToolUse",
            "session_id": "s1",
            "agent_id": "a1",
            "agent_type": "milestone-runner",
        }
        self.assertTrue(UTILS.is_subagent(child_ev, env={}))
        self.assertEqual(UTILS.subagent_type(child_ev, env={}), "milestone-runner")

        self.assertTrue(UTILS.is_subagent({"hook_event_name": "SubagentStart"}, env={}))
        self.assertEqual(UTILS.subagent_type(root_ev, env={"MILESTONE_FLOW_SUBAGENT_ROLE": "milestone-reviewer"}), "milestone-reviewer")

    def test_patch_paths_extracts_all_operations(self):
        patch = (
            "*** Begin Patch\n"
            "*** Add File: src/new.py\n+x = 1\n"
            "*** Update File: ROADMAP.md\n@@\n-a\n+b\n"
            "*** Move to: docs/moved.md\n"
            "*** Delete File: old/legacy.py\n"
            "*** End Patch\n"
        )
        self.assertEqual(
            UTILS.patch_paths(patch),
            ["src/new.py", "ROADMAP.md", "docs/moved.md", "old/legacy.py"],
        )

    def test_codex_hook_output_builders(self):
        ctx = UTILS.additional_context("UserPromptSubmit", "hello")
        self.assertEqual(
            ctx,
            {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": "hello"}},
        )
        deny = UTILS.deny_pre_tool_use("blocked")
        self.assertEqual(
            deny,
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": "blocked",
                }
            },
        )

    def test_latest_rollout_metrics(self):
        with tempfile.TemporaryDirectory() as folder:
            tr = Path(folder) / "rollout.jsonl"
            lines = [
                {"type": "event_msg", "payload": {"type": "thread_settings_applied", "thread_settings": {"model": "gpt-6.2-sol"}}},
                {"type": "response_item", "payload": {"type": "function_call", "name": "exec_command"}},
                {"type": "response_item", "payload": {"type": "custom_tool_call", "name": "apply_patch"}},
                {"type": "event_msg", "payload": {"type": "token_count", "info": {"last_token_usage": {"input_tokens": 42000}}}},
            ]
            tr.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
            self.assertEqual(UTILS.latest_rollout_metrics(tr), (2, 42000, "gpt-6.2-sol"))


if __name__ == "__main__":
    unittest.main()
