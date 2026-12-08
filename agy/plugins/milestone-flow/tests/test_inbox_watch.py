import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "inbox_watch.py"
sys.path.insert(0, str(SCRIPT.parent))

import inbox_watch as iw  # noqa: E402


class AddedLinesTest(unittest.TestCase):
    def test_inserted_lines(self):
        self.assertEqual(iw.added_lines("- a\n", "- a\n- b\n"), ["- b"])

    def test_changed_line(self):
        self.assertEqual(iw.added_lines("- a\n- b\n", "- a\n- B\n"), ["- B"])

    def test_deletion_only(self):
        self.assertEqual(iw.added_lines("- a\n- b\n", "- a\n"), [])

    def test_blank_lines_ignored(self):
        self.assertEqual(iw.added_lines("- a\n", "- a\n\n- b\n"), ["- b"])


class HookTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.root = base / "project"
        self.data = base / "data"
        self.root.mkdir()
        self.inbox = self.root / "INBOX.md"
        self._env_patch = mock.patch.dict(
            os.environ,
            {"MILESTONE_FLOW_SUBAGENT_ROLE": ""},
        )
        self._env_patch.start()

    def tearDown(self):
        self._env_patch.stop()
        self.tmp.cleanup()

    def adopt_method(self, inbox="# Inbox\n"):
        (self.root / "ROADMAP.md").write_text("# P\n")
        (self.root / ".agent" / "milestones").mkdir(parents=True)
        self.inbox.write_text(inbox)

    def event(self, name, conv="c1", root_conv="c1", **fields):
        ev = {
            "hookEventName": name,
            "conversationId": conv,
            "cwd": str(self.root),
            **fields,
        }
        if root_conv is not None:
            ev["rootConversationId"] = root_conv
        return ev

    def start(self, conv="c1"):
        return iw.on_session_start(self.event("SessionStart", conv, root_conv=conv), self.root, self.data)

    def pre_inv(self, conv="c1", **fields):
        return iw.on_pre_invocation(
            self.event("PreInvocation", conv, root_conv=conv, **fields),
            self.root,
            self.data,
        )

    def write_transcript(self, events, name="transcript.jsonl"):
        tr = Path(self.tmp.name) / name
        tr.write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")
        return tr

    @staticmethod
    def text(output):
        return output["injectSteps"][0]["systemMessage"]["systemMessage"]

    def test_silent_outside_method_projects(self):
        self.inbox.write_text("# Inbox\n")
        self.assertIsNone(self.start())
        self.inbox.write_text("# Inbox\n- new\n")
        self.assertIsNone(self.pre_inv())

    def test_session_start_points_to_contract_and_handles_status_without_guide(self):
        self.adopt_method()
        output = self.start()
        text = self.text(output)
        self.assertIn("`layout`", text)
        self.assertIn("`milestone`", text)
        self.assertIn('TypeName="self"', text)
        self.assertIn("model_profile.py", text)
        self.assertIn("read-only", text)
        self.assertIn("book/", text)
        self.assertNotIn("`guide`", text)
        self.assertNotIn("`milestone-runner`", text)
        self.assertNotIn("INBOX.md changed", text)
        self.assertNotIn("`notes`", text)
        self.assertNotIn("Project Book", text)
        self.assertNotIn("`book` skill", text)

    def test_silent_inside_subagents_via_native_root_conversation_id(self):
        self.adopt_method()
        sub_start = self.event("SessionStart", conv="sub-1", root_conv="c1")
        self.assertIsNone(iw.on_session_start(sub_start, self.root, self.data))
        self.inbox.write_text("# Inbox\n- urgent note\n")
        sub_pre = self.event("PreInvocation", conv="sub-1", root_conv="c1")
        self.assertIsNone(iw.on_pre_invocation(sub_pre, self.root, self.data))

        # Fallback without rootConversationId: empty lastUserInput
        sub_legacy = self.event("SessionStart", conv="sub-2", root_conv=None, lastUserInput="")
        self.assertIsNone(iw.on_session_start(sub_legacy, self.root, self.data))

        # Top-level session still receives SESSION_NOTE
        top_ev = self.event("SessionStart", conv="c1", root_conv="c1", lastUserInput="go")
        self.assertIsNotNone(iw.on_session_start(top_ev, self.root, self.data))

    def test_session_start_asks_for_findings_as_they_land(self):
        self.adopt_method()
        text = self.text(self.start())
        for place in (".agent/decisions.md", "INBOX.md", "roadmap", "Log", "`wrap`"):
            self.assertIn(place, text)
        self.assertNotIn("how something works", text)

    def test_session_start_names_project_notes(self):
        self.adopt_method()
        (self.root / "notes").mkdir()
        (self.root / "notes" / "index.md").write_text("# P\n")
        text = self.text(self.start())
        self.assertIn("`notes`", text)
        self.assertIn("learn how something works", text)

    def test_session_start_injects_book_note_only_when_book_exists_and_stays_silent_in_subagents(self):
        self.adopt_method()
        without_book = self.text(self.start())
        self.assertNotIn("Project Book", without_book)
        self.assertNotIn("`book` skill", without_book)

        (self.root / "book" / "posts").mkdir(parents=True)
        with_book = self.text(self.start("c2"))
        self.assertIn("Project Book", with_book)
        self.assertIn("`book` skill", with_book)
        self.assertIn("zero agent-process detail", with_book)

        sub_start = self.event("SessionStart", conv="sub-book", root_conv="c2")
        self.assertIsNone(iw.on_session_start(sub_start, self.root, self.data))

    def test_reports_user_edit_once_on_pre_invocation(self):
        self.adopt_method()
        self.start()
        self.assertIsNone(self.pre_inv())
        self.inbox.write_text("# Inbox\n- ! use sqlite\n")
        output = self.pre_inv()
        self.assertIn("- ! use sqlite", self.text(output))
        self.assertIsNone(self.pre_inv())

    def test_own_edit_is_suppressed_via_transcript_without_post_tool_use(self):
        self.adopt_method()
        self.start()
        self.inbox.write_text("# Inbox\n- written by agent\n")
        tr = self.write_transcript(
            [
                {
                    "step_index": 5,
                    "type": "PLANNER_RESPONSE",
                    "tool_calls": [
                        # Matches real agy 1.5.22 JSON-encoded string arg format.
                        {"name": "edit_file", "args": {"Path": json.dumps(str(self.inbox))}}
                    ],
                }
            ]
        )
        self.assertIsNone(self.pre_inv(transcriptPath=str(tr)))
        # Subsequent external user edit before any new planner step is STILL reported.
        self.inbox.write_text("# Inbox\n- written by agent\n- ! from user\n")
        output = self.pre_inv(transcriptPath=str(tr))
        self.assertIsNotNone(output)
        self.assertIn("- ! from user", self.text(output))

    def test_reading_inbox_counts_as_seen_via_transcript(self):
        self.adopt_method()
        self.start()
        self.inbox.write_text("# Inbox\n- new\n")
        tr = self.write_transcript(
            [
                {
                    "step_index": 7,
                    "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": "read_file", "args": {"Path": "INBOX.md"}}],
                }
            ]
        )
        self.assertIsNone(self.pre_inv(transcriptPath=str(tr)))
        self.assertIsNone(self.pre_inv(transcriptPath=str(tr)))

    def test_command_touching_inbox_counts_as_seen_via_transcript(self):
        self.adopt_method()
        self.start()
        self.inbox.write_text("# Inbox\n- new\n")
        tr = self.write_transcript(
            [
                {
                    "step_index": 9,
                    "type": "PLANNER_RESPONSE",
                    "tool_calls": [
                        {"name": "run_command", "args": {"CommandLine": json.dumps("cat INBOX.md")}}
                    ],
                }
            ]
        )
        self.assertIsNone(self.pre_inv(transcriptPath=str(tr)))

    def test_post_tool_use_handler_removed(self):
        self.assertNotIn("PostToolUse", iw.HANDLERS)

    def test_subagent_pre_invocation_runs_compaction_guard_only(self):
        self.adopt_method()
        self.inbox.write_text("# Inbox\n- ignored for subagent\n")
        tr = self.write_transcript(
            [
                {"step_index": 1, "type": "PLANNER_RESPONSE", "input_tokens": 5000, "cache_read_tokens": 0},
                {"step_index": 6, "type": "CHECKPOINT", "source": "SYSTEM"},
            ],
            name="sub_tr.jsonl",
        )
        sub_pre = self.event("PreInvocation", conv="sub-cp", root_conv="c1", transcriptPath=str(tr))
        out = iw.on_pre_invocation(sub_pre, self.root, self.data)
        self.assertIsNotNone(out)
        msg = self.text(out)
        self.assertIn("Post-compaction invariants", msg)
        self.assertNotIn("INBOX.md changed", msg)
        # Second invocation with no new checkpoint stays silent (zero warm-cache disruption).
        self.assertIsNone(iw.on_pre_invocation(sub_pre, self.root, self.data))

    def test_first_pre_invocation_without_session_start_sets_baseline(self):
        self.adopt_method(inbox="# Inbox\n- old\n")
        self.assertIsNone(self.pre_inv())
        self.inbox.write_text("# Inbox\n- old\n- new\n")
        self.assertIn("- new", self.text(self.pre_inv()))

    def test_sessions_are_independent(self):
        self.adopt_method()
        self.start("c1")
        self.start("c2")
        self.inbox.write_text("# Inbox\n- new\n")
        self.assertIsNotNone(self.pre_inv("c1"))
        self.assertIsNotNone(self.pre_inv("c2"))

    def test_long_change_is_truncated(self):
        self.adopt_method()
        self.start()
        self.inbox.write_text("# Inbox\n" + "".join(f"- n{i}\n" for i in range(40)))
        text = self.text(self.pre_inv())
        self.assertIn("- n29", text)
        self.assertNotIn("- n30", text)
        self.assertIn("10 more lines", text)


class ProjectRootTest(unittest.TestCase):
    def test_a_worktree_belongs_to_its_project(self):
        project = Path("/p/typer")
        self.assertEqual(iw.project_root(project / ".agents" / "worktrees" / "ahead-M7"), project)
        self.assertEqual(iw.project_root(project / ".claude" / "worktrees" / "ahead-M7" / "src"), project)
        self.assertEqual(iw.project_root(project), project)


class ScriptTest(unittest.TestCase):
    """Runs the script as Antigravity does: camelCase JSON on stdin, PLUGIN_DATA set."""

    def test_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, data = Path(tmp, "project"), Path(tmp, "data")
            (root / ".agent" / "milestones").mkdir(parents=True)
            (root / "ROADMAP.md").write_text("# P\n")
            (root / "INBOX.md").write_text("# Inbox\n")
            env = {
                **os.environ,
                "PLUGIN_DATA": str(data),
                "MILESTONE_FLOW_SUBAGENT_ROLE": "",
            }

            def run(event):
                done = subprocess.run(
                    [sys.executable, str(SCRIPT)],
                    input=json.dumps(event),
                    capture_output=True,
                    text=True,
                    env=env,
                    check=True,
                )
                return json.loads(done.stdout) if done.stdout else None

            base = {"conversationId": "c1", "rootConversationId": "c1", "cwd": str(root)}
            start = run({**base, "hookEventName": "SessionStart"})
            self.assertIn("`layout`", start["injectSteps"][0]["systemMessage"]["systemMessage"])
            (root / "INBOX.md").write_text("# Inbox\n- hello\n")
            pre = run({**base, "hookEventName": "PreInvocation"})
            self.assertIn("- hello", pre["injectSteps"][0]["systemMessage"]["systemMessage"])

    def test_ignores_garbage_and_other_events(self):
        for stdin in ("not json", json.dumps({"hookEventName": "Stop"})):
            done = subprocess.run(
                [sys.executable, str(SCRIPT)],
                input=stdin,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(done.stdout, "")


if __name__ == "__main__":
    unittest.main()
