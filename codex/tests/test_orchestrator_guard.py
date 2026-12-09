import importlib.util
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "plugins/milestone-flow/hooks/orchestrator_guard.py"
SPEC = importlib.util.spec_from_file_location("orchestrator_guard", SCRIPT)
GUARD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(GUARD)


def _init_repo(root: Path) -> None:
    (root / ".agent/milestones").mkdir(parents=True)
    (root / "ROADMAP.md").write_text("# Repo\n", encoding="utf-8")


def _patch_event(cwd: Path, patch: str, **extra) -> dict:
    ev = {
        "hook_event_name": "PreToolUse",
        "cwd": str(cwd),
        "tool_name": "apply_patch",
        "tool_input": {"command": patch},
    }
    ev.update(extra)
    return ev


class OrchestratorGuardTests(unittest.TestCase):
    def test_blocks_code_and_config_edits_in_root_session(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            _init_repo(root)
            ev = _patch_event(root, "*** Begin Patch\n*** Add File: src/app.py\n+x = 1\n*** End Patch\n")
            res = GUARD.on_pre_tool_use(ev, env={})
            self.assertIsNotNone(res)
            out = res["hookSpecificOutput"]
            self.assertEqual(out["hookEventName"], "PreToolUse")
            self.assertEqual(out["permissionDecision"], "deny")
            self.assertIn("src/app.py", out["permissionDecisionReason"])
            self.assertIn("milestone-runner", out["permissionDecisionReason"])

    def test_blocks_mixed_workflow_and_code_or_move_into_code(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            _init_repo(root)
            mixed = "*** Begin Patch\n*** Update File: ROADMAP.md\n@@\n+x\n*** Update File: scripts/run.py\n@@\n+y\n*** End Patch\n"
            res = GUARD.on_pre_tool_use(_patch_event(root, mixed), env={})
            self.assertIn("scripts/run.py", res["hookSpecificOutput"]["permissionDecisionReason"])

            move_out = "*** Begin Patch\n*** Update File: ROADMAP.md\n*** Move to: src/sneaky.py\n@@\n+x\n*** End Patch\n"
            res2 = GUARD.on_pre_tool_use(_patch_event(root, move_out), env={})
            self.assertIn("src/sneaky.py", res2["hookSpecificOutput"]["permissionDecisionReason"])

            # book/ is explicitly excluded from Codex allowlist
            book = "*** Begin Patch\n*** Add File: book/posts/001.md\n+# hi\n*** End Patch\n"
            res3 = GUARD.on_pre_tool_use(_patch_event(root, book), env={})
            self.assertIsNotNone(res3)

    def test_allows_workflow_and_map_files_in_root_session(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            _init_repo(root)
            allowed_paths = [
                "ROADMAP.md",
                "INBOX.md",
                "REVIEW.md",
                ".no-brief",
                ".agent/decisions.md",
                ".agent/milestones/M1-foo.md",
                "briefs/problem.md",
                "notes/index.md",
                "AGENTS.md",
                "packages/core/AGENTS.md",
                "CLAUDE.md",
                ".agents/worktrees/track-a/ROADMAP.md",
            ]
            for path in allowed_paths:
                patch = f"*** Begin Patch\n*** Update File: {path}\n@@\n+ok\n*** End Patch\n"
                self.assertIsNone(GUARD.on_pre_tool_use(_patch_event(root, patch), env={}), f"should allow {path}")

    def test_allows_subagents_on_all_files(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            _init_repo(root)
            ev = _patch_event(
                root,
                "*** Begin Patch\n*** Add File: src/app.py\n+x = 1\n*** End Patch\n",
                agent_id="uuid-1",
                agent_type="milestone-runner",
            )
            self.assertIsNone(GUARD.on_pre_tool_use(ev, env={}))

    def test_allows_side_track_worktree_edits_while_blocking_escapes_to_main_repo(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            _init_repo(root)
            wt = root / ".agents/worktrees/track-exp"
            _init_repo(wt)

            # Side-track session inside track-* worktree may edit code and TRACK.md inside its worktree.
            self.assertIsNone(
                GUARD.on_pre_tool_use(
                    _patch_event(wt, "*** Begin Patch\n*** Add File: pkg/exp.py\n+x = 1\n*** Add File: TRACK.md\n+# Track\n*** End Patch\n"),
                    env={},
                )
            )
            # Reaching outside the track worktree into the main checkout is still blocked.
            escape = GUARD.on_pre_tool_use(
                _patch_event(wt, "*** Begin Patch\n*** Add File: ../../../src/main.py\n+x = 1\n*** End Patch\n"),
                env={},
            )
            self.assertIsNotNone(escape)
            self.assertIn("src/main.py", escape["hookSpecificOutput"]["permissionDecisionReason"])

            # Reaching into a sibling track worktree is also blocked.
            sibling = root / ".agents/worktrees/track-other"
            _init_repo(sibling)
            cross = GUARD.on_pre_tool_use(
                _patch_event(wt, "*** Begin Patch\n*** Add File: ../track-other/src/hijack.py\n+x = 1\n*** End Patch\n"),
                env={},
            )
            self.assertIsNotNone(cross)
            self.assertIn("hijack.py", cross["hookSpecificOutput"]["permissionDecisionReason"])

    def test_skips_non_milestone_flow_repos_and_honors_escape_hatches(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            ev = _patch_event(root, "*** Begin Patch\n*** Add File: src/app.py\n+x = 1\n*** End Patch\n")
            self.assertIsNone(GUARD.on_pre_tool_use(ev, env={}))

            _init_repo(root)
            self.assertIsNone(GUARD.on_pre_tool_use(ev, env={"MILESTONE_FLOW_ALLOW_INLINE_EDIT": "1"}))
            self.assertIsNone(GUARD.on_pre_tool_use(ev, env={"MILESTONE_FLOW_ORCHESTRATOR_GUARD": "off"}))


if __name__ == "__main__":
    unittest.main()
