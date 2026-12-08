import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import compaction_guard as cg  # noqa: E402


class CompactionGuardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.root = self.base / "project"
        self.data = self.base / "data"
        (self.root / ".agent" / "milestones").mkdir(parents=True)
        (self.root / "ROADMAP.md").write_text("# P\n", encoding="utf-8")
        self.tr = self.base / "transcript.jsonl"
        self.diag_log = self.base / "diag.jsonl"
        self.env = {
            "MILESTONE_FLOW_COMPACTION_GUARD": "",
            "MILESTONE_FLOW_SUBAGENT_ROLE": "",
            "MILESTONE_FLOW_DIAGNOSTICS_LOG": str(self.diag_log),
        }

    def tearDown(self):
        self.tmp.cleanup()

    def append_events(self, events):
        with self.tr.open("a", encoding="utf-8") as fh:
            for e in events:
                fh.write(json.dumps(e) + "\n")

    def make_event(self, conv="c1", root_conv="c1", **extra):
        return {
            "hookEventName": "PreInvocation",
            "conversationId": conv,
            "rootConversationId": root_conv,
            "cwd": str(self.root),
            "transcriptPath": str(self.tr),
            **extra,
        }

    def test_silent_on_warm_cache_and_injects_once_per_checkpoint(self):
        self.append_events(
            [
                {"step_index": 1, "type": "PLANNER_RESPONSE", "input_tokens": 12000, "cache_read_tokens": 0, "model": "gemini-4-neon-xhigh"},
                {"step_index": 3, "type": "PLANNER_RESPONSE", "input_tokens": 2000, "cache_read_tokens": 12000, "model": "gemini-4-neon-xhigh"},
            ]
        )
        # Warm cache turns -> silent (None).
        self.assertIsNone(cg.on_pre_invocation(self.make_event(), self.root, self.data, env=self.env))

        # Compaction CHECKPOINT lands -> re-inject concise orchestrator invariants ONCE.
        self.append_events(
            [
                {"step_index": 9, "type": "CHECKPOINT", "source": "SYSTEM"},
                {"step_index": 10, "type": "PLANNER_RESPONSE", "input_tokens": 11000, "cache_read_tokens": 0, "model": "gemini-4-neon-xhigh"},
            ]
        )
        out1 = cg.on_pre_invocation(self.make_event(), self.root, self.data, env=self.env)
        self.assertIsNotNone(out1)
        msg1 = out1["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("Post-compaction invariants (milestone-flow orchestrator)", msg1)
        self.assertIn('TypeName="self"', msg1)

        # Next warm turn after compaction -> silent (zero warm-cache disruption).
        self.append_events(
            [{"step_index": 12, "type": "PLANNER_RESPONSE", "input_tokens": 2500, "cache_read_tokens": 11000}]
        )
        self.assertIsNone(cg.on_pre_invocation(self.make_event(), self.root, self.data, env=self.env))

        # Second compaction -> re-injects once again.
        self.append_events([{"step_index": 20, "type": "CHECKPOINT", "source": "SYSTEM"}])
        out2 = cg.on_pre_invocation(self.make_event(), self.root, self.data, env=self.env)
        self.assertIsNotNone(out2)
        self.assertIsNone(cg.on_pre_invocation(self.make_event(), self.root, self.data, env=self.env))

        # Diagnostics log recorded both post_compaction events.
        rows = [json.loads(line) for line in self.diag_log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([r["checkpoint_step"] for r in rows], [9, 20])
        self.assertTrue(all(r["kind"] == "post_compaction" for r in rows))

    def test_role_specific_invariants_for_worker_and_readonly_subagent(self):
        brain = self.base / "brain"
        sub_dir = brain / "root-1" / ".system_generated" / "subagents"
        sub_dir.mkdir(parents=True)
        (sub_dir / "worker-1.json").write_text(
            json.dumps({"subagentDescriptor": {"typeName": "self"}}), encoding="utf-8"
        )
        (sub_dir / "rev-1.json").write_text(
            json.dumps({"subagentDescriptor": {"typeName": "milestone-reviewer"}}), encoding="utf-8"
        )
        self.append_events([{"step_index": 15, "type": "CHECKPOINT", "source": "SYSTEM"}])

        ev_worker = self.make_event(
            conv="worker-1",
            root_conv="root-1",
            artifactDirectoryPath=str(brain / "worker-1"),
        )
        out_w = cg.on_pre_invocation(ev_worker, self.root, self.data, env=self.env)
        self.assertIn("milestone-flow worker", out_w["injectSteps"][0]["systemMessage"]["systemMessage"])
        self.assertIn("suites.py", out_w["injectSteps"][0]["systemMessage"]["systemMessage"])

        ev_rev = self.make_event(
            conv="rev-1",
            root_conv="root-1",
            artifactDirectoryPath=str(brain / "rev-1"),
        )
        out_r = cg.on_pre_invocation(ev_rev, self.root, self.data, env=self.env)
        self.assertIn("read-only subagent", out_r["injectSteps"][0]["systemMessage"]["systemMessage"])

    def test_logs_runaway_steps_and_context_silently_once_without_injecting(self):
        self.append_events(
            [
                {
                    "step_index": 151,
                    "type": "PLANNER_RESPONSE",
                    "input_tokens": 12000,
                    "cache_read_tokens": 395000,
                    "model": "gemini-4-neon-xhigh",
                }
            ]
        )
        # Must NOT inject (preserves warm KV-cache!), only log diagnostics.
        ev = self.make_event(conv="sub-runaway", root_conv="root-1")
        self.assertIsNone(cg.on_pre_invocation(ev, self.root, self.data, env=self.env))

        # Subsequent higher steps do not duplicate diagnostic lines.
        self.append_events(
            [
                {
                    "step_index": 165,
                    "type": "PLANNER_RESPONSE",
                    "input_tokens": 20000,
                    "cache_read_tokens": 410000,
                }
            ]
        )
        self.assertIsNone(cg.on_pre_invocation(ev, self.root, self.data, env=self.env))

        rows = [json.loads(line) for line in self.diag_log.read_text(encoding="utf-8").splitlines()]
        kinds = [r["kind"] for r in rows]
        self.assertEqual(kinds, ["runaway_steps", "runaway_context"])
        self.assertTrue(rows[0]["is_subagent"])
        self.assertEqual(rows[0]["step_index"], 151)
        self.assertEqual(rows[1]["prompt_tokens"], 407000)

    def test_logs_intra_delta_peak_runaway_context_before_compaction(self):
        # Single delta jumps over 400K then compacts down to 15K before PreInvocation fires.
        self.append_events(
            [
                {"step_index": 80, "type": "PLANNER_RESPONSE", "input_tokens": 20000, "cache_read_tokens": 410000, "model": "gemini-4-neon-xhigh"},
                {"step_index": 81, "type": "CHECKPOINT", "source": "SYSTEM"},
                {"step_index": 82, "type": "PLANNER_RESPONSE", "input_tokens": 15000, "cache_read_tokens": 0, "model": "gemini-4-neon-xhigh"},
            ]
        )
        ev = self.make_event(conv="sub-peak", root_conv="root-1")
        out = cg.on_pre_invocation(ev, self.root, self.data, env=self.env)
        self.assertIsNotNone(out)
        rows = [json.loads(line) for line in self.diag_log.read_text(encoding="utf-8").splitlines()]
        by_kind = {r["kind"]: r for r in rows}
        self.assertIn("runaway_context", by_kind)
        self.assertEqual(by_kind["runaway_context"]["prompt_tokens"], 430000)
        self.assertIn("post_compaction", by_kind)
        self.assertEqual(by_kind["post_compaction"]["checkpoint_step"], 81)

    def test_off_mode_and_non_method_repo_stay_silent(self):
        self.append_events([{"step_index": 10, "type": "CHECKPOINT", "source": "SYSTEM"}])
        self.assertIsNone(
            cg.on_pre_invocation(
                self.make_event(),
                self.root,
                self.data,
                env={**self.env, "MILESTONE_FLOW_COMPACTION_GUARD": "off"},
            )
        )
        non_mf = self.base / "plain"
        non_mf.mkdir()
        self.assertIsNone(cg.on_pre_invocation(self.make_event(), non_mf, self.data, env=self.env))


if __name__ == "__main__":
    unittest.main()
