import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
SCRIPT = SCRIPTS_DIR / "orchestrator_guard.py"
sys.path.insert(0, str(SCRIPTS_DIR))

import orchestrator_guard as og  # noqa: E402


class OrchestratorGuardUnitTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.root = base / "project"
        self.root.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def adopt_method(self):
        (self.root / "ROADMAP.md").write_text("# P\n", encoding="utf-8")
        (self.root / ".agent" / "milestones").mkdir(parents=True, exist_ok=True)

    def make_event(self, path, *, tool="edit_file", conv="orch-1", root_conv="orch-1", **extra):
        return {
            "hookEventName": "PreToolUse",
            "conversationId": conv,
            "rootConversationId": root_conv,
            "cwd": str(self.root),
            "lastUserInput": "Fix the bug in app.py",
            "toolCall": {"name": tool, "args": {"Path": str(path)}},
            **extra,
        }

    def run_guard(self, event, *, env=None):
        merged = {
            "MILESTONE_FLOW_SUBAGENT_ROLE": "",
            "MILESTONE_FLOW_ALLOW_INLINE_EDIT": "",
            "MILESTONE_FLOW_ORCHESTRATOR_GUARD": "",
        }
        if env:
            merged.update(env)
        with mock.patch.dict(os.environ, merged):
            return og.on_pre_tool_use(event, self.root, env=merged)

    def test_noop_outside_milestone_flow_repo(self):
        self.assertIsNone(self.run_guard(self.make_event(self.root / "app.py")))

    def test_allows_workflow_and_map_docs_and_outside_paths(self):
        self.adopt_method()
        allowed = [
            self.root / "ROADMAP.md",
            self.root / "INBOX.md",
            self.root / "REVIEW.md",
            self.root / ".no-brief",
            self.root / ".agent" / "decisions.md",
            self.root / ".agent" / "milestones" / "M1-demo.md",
            self.root / ".agent" / "archive" / "M1-demo.md",
            self.root / "briefs" / "design.md",
            self.root / "notes" / "index.md",
            self.root / "book" / "posts" / "001-intro.md",
            self.root / "book" / "glossary.md",
            self.root / "book" / "assets" / "hero.png",
            self.root / "AGENTS.md",
            self.root / "CLAUDE.md",
            self.root / "GEMINI.md",
            self.root / "pkg" / "AGENTS.md",
            Path(self.tmp.name) / "outside.py",
        ]
        for path in allowed:
            self.assertIsNone(self.run_guard(self.make_event(path)), f"should allow {path}")

    def test_blocks_code_config_and_non_workflow_files_repeatedly(self):
        self.adopt_method()
        for rel in ("app.py", "book.py", "src/book/core.py", "src/core.ts", "tests/test_app.py", "README.md", "Makefile"):
            ev = self.make_event(self.root / rel)
            out1 = self.run_guard(ev)
            out2 = self.run_guard(ev)
            self.assertEqual(out1["decision"], "deny", rel)
            self.assertIn(rel, out1["reason"])
            self.assertIn('TypeName="self"', out1["reason"])
            self.assertEqual(out2["decision"], "deny", rel)

    def test_allows_workflow_docs_inside_worktree_and_still_blocks_worktree_code(self):
        self.adopt_method()
        wt = self.root / ".agents" / "worktrees" / "ahead-M5"
        wt.mkdir(parents=True)
        for rel in (
            "ROADMAP.md",
            "INBOX.md",
            "REVIEW.md",
            ".agent/milestones/M5.md",
            "briefs/x.md",
            "notes/a.md",
            "book/posts/001-intro.md",
            "book/glossary.md",
            "AGENTS.md",
        ):
            ev = {**self.make_event(wt / rel), "cwd": str(wt)}
            self.assertIsNone(self.run_guard(ev), f"should allow worktree workflow doc {rel}")
        code_ev = {**self.make_event(wt / "app.py"), "cwd": str(wt)}
        self.assertEqual(self.run_guard(code_ev)["decision"], "deny")

    def test_off_mode_and_allow_inline_edit_bypass(self):
        self.adopt_method()
        ev = self.make_event(self.root / "app.py")
        self.assertIsNone(self.run_guard(ev, env={"MILESTONE_FLOW_ORCHESTRATOR_GUARD": "off"}))
        self.assertIsNone(self.run_guard(ev, env={"MILESTONE_FLOW_ALLOW_INLINE_EDIT": "1"}))

    def test_allows_subagents_via_native_root_conversation_id_and_env(self):
        self.adopt_method()
        # Native agy 1.5.22 subagent: conversationId != rootConversationId
        self.assertIsNone(
            self.run_guard(self.make_event(self.root / "app.py", conv="sub-1", root_conv="orch-1"))
        )
        # Explicit subagent env role
        self.assertIsNone(
            self.run_guard(
                self.make_event(self.root / "app.py"),
                env={"MILESTONE_FLOW_SUBAGENT_ROLE": "self"},
            )
        )
        # Fallback without rootConversationId: empty lastUserInput
        ev_no_root = self.make_event(self.root / "app.py", conv="brand-new-sub", lastUserInput="")
        ev_no_root.pop("rootConversationId")
        self.assertIsNone(self.run_guard(ev_no_root))

    def test_cli_end_to_end_contract(self):
        self.adopt_method()
        env = {
            **os.environ,
            "MILESTONE_FLOW_SUBAGENT_ROLE": "",
            "MILESTONE_FLOW_ALLOW_INLINE_EDIT": "",
            "MILESTONE_FLOW_ORCHESTRATOR_GUARD": "",
        }
        p_block = subprocess.run(
            [sys.executable, str(SCRIPT)],
            input=json.dumps(self.make_event(self.root / "greet.py", tool="write_file")),
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        res = json.loads(p_block.stdout)
        self.assertEqual(res["decision"], "deny")
        self.assertIn("greet.py", res["reason"])

        p_sub = subprocess.run(
            [sys.executable, str(SCRIPT)],
            input=json.dumps(
                self.make_event(self.root / "greet.py", conv="sub-1", root_conv="orch-1")
            ),
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(p_sub.stdout, "")


if __name__ == "__main__":
    unittest.main()
