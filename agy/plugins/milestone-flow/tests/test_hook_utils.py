import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import hook_utils as hu  # noqa: E402


class HookUtilsTest(unittest.TestCase):
    def test_uses_method_and_project_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "proj"
            root.mkdir()
            self.assertFalse(hu.uses_method(root))
            (root / "ROADMAP.md").write_text("# P\n", encoding="utf-8")
            self.assertFalse(hu.uses_method(root))
            (root / ".agent" / "milestones").mkdir(parents=True)
            self.assertTrue(hu.uses_method(root))

            wt1 = root / ".agents" / "worktrees" / "ahead-M1" / "src"
            wt2 = root / ".claude" / "worktrees" / "track-x"
            self.assertEqual(hu.project_root(wt1), root)
            self.assertEqual(hu.project_root(wt2), root)
            self.assertEqual(hu.project_root(root), root)

    def test_write_atomic_and_inject(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "nested" / "file.txt"
            hu.write_atomic(p, "hello\n")
            self.assertEqual(p.read_text(encoding="utf-8"), "hello\n")
        msg = hu.inject("note")
        self.assertEqual(
            msg,
            {"injectSteps": [{"systemMessage": {"systemMessage": "note"}}]},
        )

    def test_is_subagent_uses_native_root_conversation_id_and_env_fallbacks(self):
        # Top-level: conversationId == rootConversationId
        self.assertFalse(
            hu.is_subagent(
                {"conversationId": "root-1", "rootConversationId": "root-1"},
                env={},
            )
        )
        # Subagent: conversationId != rootConversationId (depth 1 or depth 2+)
        self.assertTrue(
            hu.is_subagent(
                {"conversationId": "sub-1", "rootConversationId": "root-1"},
                env={},
            )
        )
        # Explicit env override
        self.assertTrue(
            hu.is_subagent(
                {"conversationId": "root-1", "rootConversationId": "root-1"},
                env={"MILESTONE_FLOW_SUBAGENT_ROLE": "self"},
            )
        )
        # Missing rootConversationId falls back to lastUserInput == "" check
        self.assertTrue(
            hu.is_subagent({"conversationId": "sub-old", "lastUserInput": ""}, env={})
        )
        self.assertFalse(
            hu.is_subagent({"conversationId": "top-old", "lastUserInput": "go"}, env={})
        )
        self.assertFalse(hu.is_subagent({"conversationId": "top-old"}, env={}))

    def test_subagent_type_resolves_depth_1_and_depth_2_via_bfs(self):
        with tempfile.TemporaryDirectory() as tmp:
            brain = Path(tmp) / "brain"
            root_id = "root-conv"
            d1_id = "sub-self-1"
            d2_id = "sub-rev-2"

            # Depth-1 descriptor lives under root_id
            d1_dir = brain / root_id / ".system_generated" / "subagents"
            d1_dir.mkdir(parents=True)
            (d1_dir / f"{d1_id}.json").write_text(
                json.dumps({"subagentDescriptor": {"typeName": "self"}}),
                encoding="utf-8",
            )

            # Depth-2 descriptor lives under d1_id
            d2_dir = brain / d1_id / ".system_generated" / "subagents"
            d2_dir.mkdir(parents=True)
            (d2_dir / f"{d2_id}.json").write_text(
                json.dumps({"subagentDescriptor": {"typeName": "milestone-reviewer"}}),
                encoding="utf-8",
            )

            # Top-level returns None
            self.assertIsNone(
                hu.subagent_type(
                    {"conversationId": root_id, "rootConversationId": root_id},
                    brain_dir=brain,
                    env={},
                )
            )
            # Depth-1 resolves to "self"
            self.assertEqual(
                hu.subagent_type(
                    {
                        "conversationId": d1_id,
                        "rootConversationId": root_id,
                        "artifactDirectoryPath": str(brain / d1_id),
                    },
                    env={},
                ),
                "self",
            )
            # Depth-2 resolves to "milestone-reviewer" via BFS
            self.assertEqual(
                hu.subagent_type(
                    {
                        "conversationId": d2_id,
                        "rootConversationId": root_id,
                        "artifactDirectoryPath": str(brain / d2_id),
                    },
                    env={},
                ),
                "milestone-reviewer",
            )
            # Unknown subagent returns empty string (distinct from None for top-level)
            self.assertEqual(
                hu.subagent_type(
                    {"conversationId": "missing-sub", "rootConversationId": root_id},
                    brain_dir=brain,
                    env={},
                ),
                "",
            )
            # Env override wins
            self.assertEqual(
                hu.subagent_type(
                    {"conversationId": "any", "rootConversationId": root_id},
                    brain_dir=brain,
                    env={"MILESTONE_FLOW_SUBAGENT_ROLE": "research"},
                ),
                "research",
            )

    def test_latest_prompt_usage(self):
        with tempfile.TemporaryDirectory() as tmp:
            tr = Path(tmp) / "transcript.jsonl"
            tr.write_text(
                "\n".join(
                    [
                        json.dumps({"type": "USER_INPUT", "content": "hi"}),
                        json.dumps(
                            {
                                "type": "PLANNER_RESPONSE",
                                "model": "gemini-4-neon-xhigh",
                                "input_tokens": 1000,
                                "cache_read_tokens": 500,
                            }
                        ),
                        "not json",
                        json.dumps(
                            {
                                "type": "PLANNER_RESPONSE",
                                "model": "gemini-4-neon-xhigh",
                                "input_tokens": 2000,
                                "cache_read_tokens": 3000,
                            }
                        ),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            self.assertEqual(hu.latest_prompt_usage(tr), (5000, "gemini-4-neon-xhigh", None))
            self.assertIsNone(hu.latest_prompt_usage(Path(tmp) / "missing.jsonl"))

    def test_decode_tool_arg_handles_json_encoded_and_plain_values(self):
        self.assertEqual(hu.decode_tool_arg('"/tmp/INBOX.md"'), "/tmp/INBOX.md")
        self.assertEqual(hu.decode_tool_arg('"line1\\nline2"'), "line1\nline2")
        self.assertEqual(hu.decode_tool_arg("/tmp/INBOX.md"), "/tmp/INBOX.md")
        self.assertEqual(hu.decode_tool_arg('["a", "b"]'), ["a", "b"])
        self.assertEqual(hu.decode_tool_arg('"unterminated'), '"unterminated')
        self.assertIsNone(hu.decode_tool_arg(None))


if __name__ == "__main__":
    unittest.main()
