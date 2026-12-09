import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "plugins/milestone-flow/hooks/compaction_guard.py"
SPEC = importlib.util.spec_from_file_location("compaction_guard", SCRIPT)
GUARD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(GUARD)


def _init_repo(root: Path) -> None:
    (root / ".agent/milestones").mkdir(parents=True)
    (root / "ROADMAP.md").write_text("# Repo\n", encoding="utf-8")


class CompactionGuardTests(unittest.TestCase):
    def test_session_start_compact_injects_invariants_and_startup_is_silent(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            _init_repo(root)
            data = root / "data"
            diag = root / "diag.jsonl"
            env = {"MILESTONE_FLOW_DIAGNOSTICS_LOG": str(diag)}

            startup = {"cwd": str(root), "session_id": "s1", "hook_event_name": "SessionStart", "source": "startup"}
            self.assertIsNone(GUARD.handle(startup, data, env=env, now=100.0))

            compact = {"cwd": str(root), "session_id": "s1", "hook_event_name": "SessionStart", "source": "compact"}
            res = GUARD.handle(compact, data, env=env, now=200.0)
            self.assertIsNotNone(res)
            self.assertEqual(res["hookSpecificOutput"]["hookEventName"], "SessionStart")
            ctx = res["hookSpecificOutput"]["additionalContext"]
            self.assertIn("Post-compaction invariants", ctx)
            self.assertIn("milestone-runner", ctx)
            self.assertNotIn("book/", ctx)

            rows = [json.loads(line) for line in diag.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["kind"], "post_compaction")

    def test_post_compact_is_silent_and_deduplicates_with_session_start_compact(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            _init_repo(root)
            data = root / "data"
            diag = root / "diag.jsonl"
            env = {"MILESTONE_FLOW_DIAGNOSTICS_LOG": str(diag)}

            pc = {"cwd": str(root), "session_id": "s1", "hook_event_name": "PostCompact", "trigger": "auto"}
            # PostCompact schema forbids hookSpecificOutput -> must return None (empty stdout).
            self.assertIsNone(GUARD.handle(pc, data, env=env, now=1000.0))

            # Immediately following SessionStart(source="compact") still injects invariants
            # without writing a duplicate post_compaction diagnostic row.
            ss = {"cwd": str(root), "session_id": "s1", "hook_event_name": "SessionStart", "source": "compact"}
            res = GUARD.handle(ss, data, env=env, now=1001.0)
            self.assertIsNotNone(res)
            rows = [json.loads(line) for line in diag.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["trigger"], "auto")

            # Subagent PostCompact also logs cleanly with agent_type and stays silent.
            sub_pc = {
                "cwd": str(root),
                "session_id": "s1",
                "agent_id": "sub-1",
                "agent_type": "milestone-runner",
                "hook_event_name": "PostCompact",
                "trigger": "auto",
            }
            self.assertIsNone(GUARD.handle(sub_pc, data, env=env, now=1002.0))
            rows = [json.loads(line) for line in diag.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(rows), 2)
            self.assertTrue(rows[1]["is_subagent"])
            self.assertEqual(rows[1]["agent_type"], "milestone-runner")

    def test_runaway_diagnostics_logged_once_incrementally(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            _init_repo(root)
            data = root / "data"
            diag = root / "diag.jsonl"
            env = {"MILESTONE_FLOW_DIAGNOSTICS_LOG": str(diag)}
            rollout = root / "rollout.jsonl"

            lines = [
                json.dumps({"type": "response_item", "payload": {"type": "function_call", "name": "exec_command"}})
                for _ in range(155)
            ]
            lines.append(
                json.dumps({
                    "type": "event_msg",
                    "payload": {"type": "token_count", "info": {"last_token_usage": {"input_tokens": 410_000}}},
                })
            )
            rollout.write_text("\n".join(lines) + "\n", encoding="utf-8")

            ev = {"cwd": str(root), "session_id": "s2", "transcript_path": str(rollout), "model": "gpt-6.2-sol"}
            GUARD.check_runaway(ev, root, data, env=env)
            GUARD.check_runaway(ev, root, data, env=env)  # idempotent on second call

            rows = [json.loads(line) for line in diag.read_text(encoding="utf-8").splitlines()]
            kinds = [r["kind"] for r in rows]
            self.assertEqual(kinds, ["runaway_steps", "runaway_context"])
            self.assertEqual(rows[0]["step_count"], 155)
            self.assertEqual(rows[1]["prompt_tokens"], 410_000)

    def test_disabled_via_env(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            _init_repo(root)
            ev = {"cwd": str(root), "session_id": "s3", "hook_event_name": "SessionStart", "source": "compact"}
            self.assertIsNone(GUARD.handle(ev, root / "data", env={"MILESTONE_FLOW_COMPACTION_GUARD": "off"}))


if __name__ == "__main__":
    unittest.main()
