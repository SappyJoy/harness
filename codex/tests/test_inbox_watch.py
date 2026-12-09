import importlib.util
import json
import os
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "plugins/milestone-flow/hooks/inbox_watch.py"
HOOKS_JSON = ROOT / "plugins/milestone-flow/hooks/hooks.json"

SPEC = importlib.util.spec_from_file_location("inbox_watch", SCRIPT)
WATCH = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(WATCH)


def _init_project(root: Path, inbox_text: str = "# Inbox\n") -> Path:
    (root / ".agent/milestones").mkdir(parents=True)
    (root / "ROADMAP.md").write_text("# Example\n", encoding="utf-8")
    inbox = root / "INBOX.md"
    inbox.write_text(inbox_text, encoding="utf-8")
    return inbox


class InboxWatchTests(unittest.TestCase):
    def test_hooks_json_has_zero_post_tool_use(self):
        hooks = json.loads(HOOKS_JSON.read_text(encoding="utf-8"))["hooks"]
        self.assertNotIn("PostToolUse", hooks)
        self.assertIn("SessionStart", hooks)
        self.assertIn("UserPromptSubmit", hooks)
        self.assertIn("PostCompact", hooks)
        self.assertIn("PreToolUse", hooks)

    def test_delivers_external_edit_once_on_user_prompt_submit_from_subdir(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            inbox = _init_project(root, "# Inbox\n\n## Notes\n")
            (root / "src").mkdir()
            data = root / "data"
            event = {
                "cwd": str(root / "src"),
                "session_id": "one",
                "hook_event_name": "SessionStart",
                "source": "startup",
            }
            out = WATCH.handle(event, data)
            self.assertIsNotNone(out)
            self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "SessionStart")
            self.assertIn("milestone-flow", out["hookSpecificOutput"]["additionalContext"])
            self.assertIn("milestone-runner", out["hookSpecificOutput"]["additionalContext"])

            inbox.write_text(inbox.read_text(encoding="utf-8") + "- ! Please check the login flow\n", encoding="utf-8")
            prompt_ev = {
                "cwd": str(root / "src"),
                "session_id": "one",
                "hook_event_name": "UserPromptSubmit",
                "prompt": "continue",
            }
            res = WATCH.handle(prompt_ev, data)
            self.assertIsNotNone(res)
            self.assertEqual(res["hookSpecificOutput"]["hookEventName"], "UserPromptSubmit")
            self.assertIn("Please check the login flow", res["hookSpecificOutput"]["additionalContext"])
            # Second prompt with no new edit is silent.
            self.assertIsNone(WATCH.handle(prompt_ev, data))

    def test_ignores_post_tool_use_and_subagents(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            inbox = _init_project(root)
            data = root / "data"
            WATCH.handle({"cwd": str(root), "session_id": "s1", "hook_event_name": "SessionStart"}, data)
            inbox.write_text("# Inbox\n- external note\n", encoding="utf-8")
            # PostToolUse is completely ignored.
            self.assertIsNone(WATCH.handle({"cwd": str(root), "session_id": "s1", "hook_event_name": "PostToolUse"}, data))
            # Subagent UserPromptSubmit / SessionStart is ignored without consuming snapshot.
            self.assertIsNone(
                WATCH.handle(
                    {
                        "cwd": str(root),
                        "session_id": "s1",
                        "agent_id": "child-1",
                        "agent_type": "milestone-runner",
                        "hook_event_name": "UserPromptSubmit",
                    },
                    data,
                )
            )
            # Orchestrator still gets the external edit on next UserPromptSubmit.
            res = WATCH.handle({"cwd": str(root), "session_id": "s1", "hook_event_name": "UserPromptSubmit"}, data)
            self.assertIn("external note", res["hookSpecificOutput"]["additionalContext"])

    def test_session_start_compact_is_silent_and_preserves_snapshot(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            inbox = _init_project(root)
            data = root / "data"
            WATCH.handle({"cwd": str(root), "session_id": "s1", "hook_event_name": "SessionStart", "source": "startup"}, data)
            inbox.write_text("# Inbox\n- added before compact\n", encoding="utf-8")
            self.assertIsNone(
                WATCH.handle({"cwd": str(root), "session_id": "s1", "hook_event_name": "SessionStart", "source": "compact"}, data)
            )
            # Snapshot was preserved, so next UserPromptSubmit still delivers the change.
            res = WATCH.handle({"cwd": str(root), "session_id": "s1", "hook_event_name": "UserPromptSubmit"}, data)
            self.assertIn("added before compact", res["hookSpecificOutput"]["additionalContext"])

    def test_suppresses_codex_apply_patch_self_edit_but_delivers_concurrent_user_line(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            inbox = _init_project(root)
            data = root / "data"
            rollout = root / "rollout.jsonl"
            rollout.write_text("", encoding="utf-8")
            WATCH.handle({"cwd": str(root), "session_id": "s1", "hook_event_name": "SessionStart"}, data)

            # Codex edits INBOX.md via apply_patch.
            inbox.write_text("# Inbox\n- Codex idea (Codex, 2026-12-09)\n", encoding="utf-8")
            patch = "*** Begin Patch\n*** Update File: INBOX.md\n@@\n # Inbox\n+- Codex idea (Codex, 2026-12-09)\n*** End Patch\n"
            rollout.write_text(
                json.dumps({
                    "type": "response_item",
                    "payload": {"type": "custom_tool_call", "call_id": "call_1", "name": "apply_patch", "input": patch},
                })
                + "\n"
                + json.dumps({
                    "type": "event_msg",
                    "payload": {"type": "item_completed", "item": {"type": "FileChange", "id": "call_1", "changes": {str(inbox): {"type": "update"}}}},
                })
                + "\n",
                encoding="utf-8",
            )
            ev = {
                "cwd": str(root),
                "session_id": "s1",
                "hook_event_name": "UserPromptSubmit",
                "transcript_path": str(rollout),
            }
            self.assertIsNone(WATCH.handle(ev, data))

            # Now Codex adds another note AND user concurrently adds an urgent note before next prompt.
            inbox.write_text(
                "# Inbox\n- Codex idea (Codex, 2026-12-09)\n- Second codex idea\n- ! Urgent user note\n",
                encoding="utf-8",
            )
            patch2 = "*** Begin Patch\n*** Update File: INBOX.md\n@@\n+- Second codex idea\n*** End Patch\n"
            with rollout.open("a", encoding="utf-8") as fh:
                fh.write(
                    json.dumps({
                        "type": "response_item",
                        "payload": {"type": "custom_tool_call", "call_id": "call_2", "name": "apply_patch", "input": patch2},
                    })
                    + "\n"
                )
            res = WATCH.handle(ev, data)
            self.assertIsNotNone(res)
            ctx = res["hookSpecificOutput"]["additionalContext"]
            self.assertIn("Urgent user note", ctx)
            self.assertNotIn("Second codex idea", ctx)

    def test_suppresses_codex_bash_inbox_edit_and_delivers_subsequent_user_edit(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            inbox = _init_project(root)
            data = root / "data"
            rollout = root / "rollout.jsonl"
            WATCH.handle({"cwd": str(root), "session_id": "s1", "hook_event_name": "SessionStart"}, data)

            inbox.write_text("# Inbox\n- added by script\n", encoding="utf-8")
            rollout.write_text(
                json.dumps({
                    "type": "response_item",
                    "payload": {
                        "type": "function_call",
                        "call_id": "sh_1",
                        "name": "exec_command",
                        "arguments": json.dumps({"cmd": "python3 scripts/inbox_cap.py"}),
                    },
                })
                + "\n",
                encoding="utf-8",
            )
            ev = {
                "cwd": str(root),
                "session_id": "s1",
                "hook_event_name": "UserPromptSubmit",
                "transcript_path": str(rollout),
            }
            self.assertIsNone(WATCH.handle(ev, data))

            # Subsequent external user edit with same rollout offset MUST be delivered.
            inbox.write_text("# Inbox\n- added by script\n- user follow-up\n", encoding="utf-8")
            res = WATCH.handle(ev, data)
            self.assertIn("user follow-up", res["hookSpecificOutput"]["additionalContext"])

    def test_readonly_inbox_read_and_noop_turn_do_not_swallow_later_user_edit(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            inbox = _init_project(root)
            data = root / "data"
            rollout = root / "rollout.jsonl"
            rollout.write_text("", encoding="utf-8")
            ev_ss = {
                "cwd": str(root),
                "session_id": "s_ro",
                "hook_event_name": "SessionStart",
                "transcript_path": str(rollout),
            }
            WATCH.handle(ev_ss, data)

            # Turn 1: Codex runs read-only cat INBOX.md and no-op inbox_cap.py (INBOX.md unchanged).
            rollout.write_text(
                json.dumps({
                    "type": "response_item",
                    "payload": {"type": "function_call", "call_id": "ro1", "name": "exec_command", "arguments": json.dumps({"cmd": "cat INBOX.md"})},
                })
                + "\n"
                + json.dumps({
                    "type": "event_msg",
                    "payload": {
                        "type": "item_completed",
                        "item": {
                            "type": "CommandExecution",
                            "id": "ce_ro1",
                            "command": ["/usr/bin/bash", "-lc", "cat INBOX.md"],
                            "parsed_cmd": [{"type": "read", "cmd": "cat INBOX.md", "path": "INBOX.md"}],
                        },
                    },
                })
                + "\n"
                + json.dumps({
                    "type": "event_msg",
                    "payload": {
                        "type": "item_completed",
                        "item": {
                            "type": "CommandExecution",
                            "id": "ce_noop",
                            "command": ["/usr/bin/bash", "-lc", "python3 scripts/inbox_cap.py"],
                            "parsed_cmd": [{"type": "unknown", "cmd": "python3 scripts/inbox_cap.py"}],
                        },
                    },
                })
                + "\n",
                encoding="utf-8",
            )
            ev_prompt = {
                "cwd": str(root),
                "session_id": "s_ro",
                "hook_event_name": "UserPromptSubmit",
                "transcript_path": str(rollout),
            }
            # Turn 2: no change on disk -> silent, advances rollout offset.
            self.assertIsNone(WATCH.handle(ev_prompt, data))

            # Turn 3: user externally appends urgent note (and Codex also ran cat INBOX.md in Turn 2).
            with rollout.open("a", encoding="utf-8") as fh:
                fh.write(
                    json.dumps({
                        "type": "response_item",
                        "payload": {"type": "function_call", "call_id": "ro2", "name": "exec_command", "arguments": json.dumps({"cmd": "cat INBOX.md"})},
                    })
                    + "\n"
                )
            inbox.write_text("# Inbox\n- ! Urgent user bug fix\n", encoding="utf-8")
            res = WATCH.handle(ev_prompt, data)
            self.assertIsNotNone(res)
            self.assertIn("Urgent user bug fix", res["hookSpecificOutput"]["additionalContext"])

    def test_functions_exec_file_change_unified_diff_suppresses_codex_only_not_concurrent_user_edit(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            inbox = _init_project(root)
            data = root / "data"
            rollout = root / "rollout.jsonl"
            rollout.write_text("", encoding="utf-8")
            WATCH.handle(
                {"cwd": str(root), "session_id": "s_fc", "hook_event_name": "SessionStart", "transcript_path": str(rollout)},
                data,
            )

            # gpt-6.2-sol calls tools.apply_patch inside functions:exec -> emits FileChange with unified_diff.
            rollout.write_text(
                json.dumps({
                    "type": "response_item",
                    "payload": {"type": "custom_tool_call", "call_id": "ce1", "name": "exec", "input": "await tools.apply_patch(...)"},
                })
                + "\n"
                + json.dumps({
                    "type": "event_msg",
                    "payload": {
                        "type": "item_completed",
                        "item": {
                            "type": "FileChange",
                            "id": "exec-uuid-1",
                            "changes": {
                                str(inbox.resolve()): {
                                    "type": "update",
                                    "unified_diff": "@@ -1 +1,2 @@\n # Inbox\n+- codex via exec\n",
                                    "move_path": None,
                                }
                            },
                        },
                    },
                })
                + "\n",
                encoding="utf-8",
            )
            # Both Codex's edit and a concurrent user urgent edit exist on disk.
            inbox.write_text("# Inbox\n- codex via exec\n- ! Concurrent user note\n", encoding="utf-8")
            ev = {"cwd": str(root), "session_id": "s_fc", "hook_event_name": "UserPromptSubmit", "transcript_path": str(rollout)}
            res = WATCH.handle(ev, data)
            self.assertIsNotNone(res)
            ctx = res["hookSpecificOutput"]["additionalContext"]
            self.assertIn("Concurrent user note", ctx)
            self.assertNotIn("codex via exec", ctx)

    def test_readonly_dev_null_or_arrow_and_partial_jsonl_line_handled_cleanly(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            inbox = _init_project(root)
            data = root / "data"
            rollout = root / "rollout.jsonl"
            rollout.write_text("", encoding="utf-8")
            WATCH.handle(
                {"cwd": str(root), "session_id": "s_edge", "hook_event_name": "SessionStart", "transcript_path": str(rollout)},
                data,
            )

            # Turn 1: read-only commands with 2>/dev/null and '->' plus matching readonly CommandExecution
            rollout.write_text(
                json.dumps({
                    "type": "response_item",
                    "payload": {"type": "function_call", "call_id": "c1", "name": "exec_command", "arguments": json.dumps({"cmd": "cat INBOX.md 2>/dev/null || true"})},
                })
                + "\n"
                + json.dumps({
                    "type": "event_msg",
                    "payload": {"type": "item_completed", "item": {"type": "CommandExecution", "id": "c1", "command": ["/usr/bin/bash", "-lc", "cat INBOX.md 2>/dev/null || true"], "parsed_cmd": [{"type": "read", "cmd": "cat INBOX.md"}]}},
                })
                + "\n"
                + json.dumps({
                    "type": "response_item",
                    "payload": {"type": "function_call", "call_id": "c2", "name": "exec_command", "arguments": json.dumps({"cmd": 'rg "a -> b" INBOX.md'})},
                })
                + "\n"
                + json.dumps({
                    "type": "event_msg",
                    "payload": {"type": "item_completed", "item": {"type": "CommandExecution", "id": "c2", "command": ["/usr/bin/bash", "-lc", 'rg "a -> b" INBOX.md'], "parsed_cmd": [{"type": "search", "cmd": 'rg "a -> b" INBOX.md'}]}},
                })
                + "\n",
                encoding="utf-8",
            )
            inbox.write_text("# Inbox\n- ! Urgent user note\n", encoding="utf-8")
            ev = {"cwd": str(root), "session_id": "s_edge", "hook_event_name": "UserPromptSubmit", "transcript_path": str(rollout)}
            res = WATCH.handle(ev, data)
            self.assertIsNotNone(res)
            self.assertIn("Urgent user note", res["hookSpecificOutput"]["additionalContext"])

            # Partial JSONL line at EOF on unchanged prompt must NOT advance cursor mid-line.
            fc_line = json.dumps({
                "type": "event_msg",
                "payload": {
                    "type": "item_completed",
                    "item": {
                        "type": "FileChange",
                        "id": "fc-partial",
                        "changes": {str(inbox.resolve()): {"type": "update", "unified_diff": "@@\n+- codex split note\n"}},
                    },
                },
            }) + "\n"
            half = len(fc_line) // 2
            with rollout.open("a", encoding="utf-8") as fh:
                fh.write(fc_line[:half])
            self.assertIsNone(WATCH.handle(ev, data))

            # Remaining half flushes + Codex edit lands on disk -> MUST still suppress Codex's note.
            with rollout.open("a", encoding="utf-8") as fh:
                fh.write(fc_line[half:])
            inbox.write_text("# Inbox\n- ! Urgent user note\n- codex split note\n", encoding="utf-8")
            self.assertIsNone(WATCH.handle(ev, data))

    def test_notes_pointer_and_stale_snapshot_pruning(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            _init_project(root)
            (root / "notes").mkdir()
            (root / "notes/index.md").write_text("# Notes\n", encoding="utf-8")
            data = root / "data"
            old_snap = data / "inbox-snapshots" / "stale.md"
            old_snap.parent.mkdir(parents=True)
            old_snap.write_text("old", encoding="utf-8")
            ancient = time.time() - (20 * 24 * 3600)
            os.utime(old_snap, (ancient, ancient))

            res = WATCH.handle({"cwd": str(root), "session_id": "s2", "hook_event_name": "SessionStart"}, data)
            ctx = res["hookSpecificOutput"]["additionalContext"]
            self.assertIn("notes/", ctx)
            self.assertNotIn("book/", ctx)
            self.assertFalse(old_snap.exists())


if __name__ == "__main__":
    unittest.main()
