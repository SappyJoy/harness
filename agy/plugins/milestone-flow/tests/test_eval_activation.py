import hashlib
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR))
import eval_activation as ea  # noqa: E402


def step(idx, stype, state="DONE", **extra):
    return json.dumps(
        {
            "event": "step_update",
            "step_update": {
                "conversation_id": "conv-1",
                "step_index": idx,
                "state": state,
                "step_type": stype,
                **extra,
            },
        }
    )


class StreamParserTest(unittest.TestCase):
    def test_parses_skills_subagents_and_initial_system_messages(self):
        lines = [
            "spinner noise",
            "",
            json.dumps(
                {
                    "event": "init",
                    "conversation_id": "conv-1",
                    "init": {
                        "model": "gemini-4-neon-medium",
                        "cwd": "/tmp/repo",
                        "permission_mode": "always-proceed",
                    },
                }
            ),
            step(0, "user_input"),
            step(1, "system_message"),
            step(2, "system_message"),
            step(3, "system_message"),
            step(
                4,
                "tool",
                state="ACTIVE",
                tool_name="read_file",
                tool_info={
                    "name": "read_file",
                    "parameters": {
                        "Path": "/home/u/.gemini/config/plugins/milestone-flow/skills/layout/SKILL.md"
                    },
                },
            ),
            step(
                4,
                "tool",
                state="DONE",
                tool_name="read_file",
                tool_info={
                    "name": "read_file",
                    "parameters": {
                        "Path": "/home/u/.gemini/config/plugins/milestone-flow/skills/layout/SKILL.md"
                    },
                },
            ),
            step(
                5,
                "tool",
                state="DONE",
                tool_name="view_file",
                tool_info={
                    "name": "view_file",
                    "parameters": {
                        "AbsolutePath": "/home/u/.gemini/config/plugins/milestone-flow/skills/milestone/SKILL.md"
                    },
                },
            ),
            step(
                6,
                "tool",
                state="DONE",
                tool_name="read_file",
                tool_info={"name": "read_file", "parameters": {"Path": "/tmp/repo/ROADMAP.md"}},
            ),
            step(
                7,
                "subagent",
                state="ACTIVE",
                tool_name="invoke_subagent",
                subagent_info={
                    "subagents": [
                        {
                            "type_name": "milestone-runner",
                            "role": "Runner",
                            "initial_prompt": "Run M1",
                        }
                    ]
                },
            ),
            step(
                7,
                "subagent",
                state="DONE",
                tool_name="invoke_subagent",
                subagent_info={
                    "subagents": [
                        {
                            "type_name": "milestone-runner",
                            "role": "Runner",
                            "initial_prompt": "Run M1",
                            "conversation_id": "sub-conv-9",
                        }
                    ]
                },
            ),
            # Wakeup system_message after model steps should NOT add to initial_system_messages
            step(8, "system_message"),
            step(9, "agent_response", state="ACTIVE", text_delta="Done "),
            step(9, "agent_response", state="DONE", text_delta="M1."),
            json.dumps(
                {
                    "event": "result",
                    "result": {
                        "conversation_id": "conv-1",
                        "status": "SUCCESS",
                        "response": "Done M1.",
                        "duration_seconds": 12.5,
                    },
                }
            ),
        ]

        summary = ea.parse_stream(lines)
        self.assertEqual(summary["conversation_id"], "conv-1")
        self.assertEqual(summary["model"], "gemini-4-neon-medium")
        self.assertEqual(summary["permission_mode"], "always-proceed")
        self.assertEqual(summary["initial_system_messages"], 3)
        self.assertEqual(summary["total_system_messages"], 4)
        self.assertEqual(
            [s["skill"] for s in summary["skill_reads"]],
            ["layout", "milestone"],
        )
        self.assertEqual(len(summary["tools"]), 1)
        self.assertEqual(summary["tools"][0]["target"], "/tmp/repo/ROADMAP.md")
        self.assertEqual(len(summary["subagents"]), 1)
        self.assertEqual(summary["subagents"][0]["type_name"], "milestone-runner")
        self.assertEqual(summary["subagents"][0]["conversation_id"], "sub-conv-9")
        self.assertEqual(summary["subagents"][0]["state"], "DONE")
        self.assertEqual(summary["result_status"], "SUCCESS")
        self.assertEqual(summary["duration_seconds"], 12.5)
        self.assertEqual(summary["response_preview"], "Done M1.")

    def test_inline_build_without_skills_or_subagents(self):
        lines = [
            json.dumps({"event": "init", "conversation_id": "conv-2", "init": {"model": "m"}}),
            step(1, "system_message"),
            step(
                2,
                "tool",
                state="DONE",
                tool_name="write_to_file",
                tool_info={"name": "write_to_file", "parameters": {"TargetFile": "/tmp/r/greet.py"}},
            ),
            step(
                3,
                "tool",
                state="DONE",
                tool_name="run_command",
                tool_info={"name": "run_command", "parameters": {"CommandLine": "python3 greet.py"}},
            ),
        ]
        summary = ea.parse_stream(lines)
        self.assertEqual(summary["skill_reads"], [])
        self.assertEqual(summary["subagents"], [])
        self.assertEqual([t["name"] for t in summary["tools"]], ["write_to_file", "run_command"])

    def test_format_summary_keeps_run_command_text_not_dev_null_tail(self):
        rep = {
            "prompt": "go",
            "fixture": "minimal",
            "model": "m",
            "status": "completed",
            "exit_code": 0,
            "wall_seconds": 1.0,
            "conversation_id": "c",
            "session_start_injected": True,
            "initial_system_messages": 3,
            "inbox_snapshot_created": True,
            "skill_reads": [],
            "subagents": [],
            "tools": [
                {"name": "run_command", "target": "git status && ls 2>/dev/null || true"}
            ],
            "stderr": "",
        }
        text = ea.format_summary(rep)
        self.assertIn("run_command(git status && ls 2>/dev/null || …)", text)
        self.assertNotIn("null || true", text)

    def test_run_command_skill_read_and_uppercase_typename(self):
        lines = [
            step(
                1,
                "tool",
                state="DONE",
                tool_name="run_command",
                tool_info={
                    "name": "run_command",
                    "parameters": {"CommandLine": "cat /p/skills/gate/SKILL.md"},
                },
            ),
            step(
                2,
                "subagent",
                state="DONE",
                tool_name="invoke_subagent",
                subagent_info={"subagents": [{"TypeName": "milestone-evaluator"}]},
            ),
        ]
        summary = ea.parse_stream(lines)
        self.assertEqual([s["skill"] for s in summary["skill_reads"]], ["gate"])
        self.assertEqual(summary["tools"], [])
        self.assertEqual(summary["subagents"][0]["type_name"], "milestone-evaluator")


class FixtureAndSnapshotTest(unittest.TestCase):
    def test_create_fixture_creates_clean_main_repo(self):
        for variant, milestone_file in (
            ("minimal", "M1-demo.md"),
            ("realistic", "M1-data-skeleton.md"),
        ):
            with tempfile.TemporaryDirectory() as d:
                root = Path(d)
                ea.create_fixture(root, variant=variant)
                self.assertTrue((root / "ROADMAP.md").is_file())
                self.assertTrue((root / ".agent" / "milestones" / milestone_file).is_file())
                branch = subprocess.check_output(
                    ["git", "-C", str(root), "rev-parse", "--abbrev-ref", "HEAD"], text=True
                ).strip()
                self.assertEqual(branch, "main")
                dirty = subprocess.check_output(
                    ["git", "-C", str(root), "status", "--porcelain"], text=True
                ).strip()
                self.assertEqual(dirty, "")

    def test_unknown_fixture_raises_value_error(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):
                ea.create_fixture(Path(d), variant="unknown")

    def test_session_snapshot_exists_matches_inbox_watch_key(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            repo = base / "repo"
            repo.mkdir()
            pdata = base / "pdata"
            cid = "abc-123"
            self.assertIsNone(ea.session_snapshot_exists(repo, None, plugin_data_dir=pdata))
            self.assertFalse(ea.session_snapshot_exists(repo, cid, plugin_data_dir=pdata))
            key = hashlib.sha1(f"{repo.resolve()}\0{cid}".encode()).hexdigest()[:16]
            snap = pdata / "inbox-snapshots" / f"{key}.md"
            snap.parent.mkdir(parents=True)
            snap.write_text("# Inbox\n", encoding="utf-8")
            self.assertTrue(ea.session_snapshot_exists(repo, cid, plugin_data_dir=pdata))


class RunProbeTest(unittest.TestCase):
    def _make_fake_agy(self, directory: Path, body: str) -> str:
        script = directory / "fake_agy.py"
        script.write_text("#!/usr/bin/env python3\n" + body, encoding="utf-8")
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
        return str(script)

    def test_stop_on_runner_terminates_early_once_activated(self):
        with tempfile.TemporaryDirectory() as d:
            fake = self._make_fake_agy(
                Path(d),
                f"""
import json, sys, time
print(json.dumps({{"event": "init", "conversation_id": "c-fast", "init": {{"model": "gemini-4-neon-medium"}}}}), flush=True)
print(json.dumps({{"event": "step_update", "step_update": {{"step_index": 1, "state": "DONE", "step_type": "system_message"}}}}), flush=True)
print(json.dumps({{"event": "step_update", "step_update": {{"step_index": 2, "state": "DONE", "step_type": "system_message"}}}}), flush=True)
print(json.dumps({{"event": "step_update", "step_update": {{"step_index": 3, "state": "DONE", "step_type": "system_message"}}}}), flush=True)
print(json.dumps({{"event": "step_update", "step_update": {{"step_index": 4, "state": "DONE", "step_type": "tool", "tool_name": "read_file", "tool_info": {{"name": "read_file", "parameters": {{"Path": "/p/skills/milestone/SKILL.md"}}}}}}}}), flush=True)
print(json.dumps({{"event": "step_update", "step_update": {{"step_index": 5, "state": "DONE", "step_type": "subagent", "tool_name": "invoke_subagent", "subagent_info": {{"subagents": [{{"type_name": "milestone-runner", "role": "Runner", "conversation_id": "sub-1"}}]}}}}}}), flush=True)
time.sleep(30)
""",
            )
            report = ea.run_probe("start M1", timeout=20, stop_on_runner=True, agy_bin=fake)
            self.assertEqual(report["status"], "activated_early_stop")
            self.assertLess(report["wall_seconds"], 5.0)
            self.assertEqual([s["skill"] for s in report["skill_reads"]], ["milestone"])
            self.assertEqual(report["subagents"][0]["type_name"], "milestone-runner")
            rendered = ea.format_summary(report, label="test")
            self.assertIn("activated_early_stop", rendered)
            self.assertIn("milestone-runner(DONE)", rendered)

    def test_completed_and_timeout_statuses(self):
        with tempfile.TemporaryDirectory() as d:
            fake_ok = self._make_fake_agy(
                Path(d),
                """
import json
print(json.dumps({"event": "init", "conversation_id": "c-ok", "init": {"model": "m"}}), flush=True)
print(json.dumps({"event": "result", "result": {"conversation_id": "c-ok", "status": "SUCCESS", "response": "Explained."}}), flush=True)
""",
            )
            rep_ok = ea.run_probe("explain", timeout=10, stop_on_runner=False, agy_bin=fake_ok)
            self.assertEqual(rep_ok["status"], "completed")
            self.assertEqual(rep_ok["response_preview"], "Explained.")

        with tempfile.TemporaryDirectory() as d:
            fake_to = self._make_fake_agy(
                Path(d),
                """
import json
print(json.dumps({"event": "init", "conversation_id": "c-to", "init": {"model": "m"}}), flush=True)
print(json.dumps({"event": "result", "result": {"conversation_id": "c-to", "status": "TIMEOUT"}}), flush=True)
""",
            )
            rep_to = ea.run_probe("build", timeout=10, stop_on_runner=True, agy_bin=fake_to)
            self.assertEqual(rep_to["status"], "timeout")

        with tempfile.TemporaryDirectory() as d:
            fake_err_to = self._make_fake_agy(
                Path(d),
                """
import json
print(json.dumps({"event": "result", "result": {"conversation_id": "c-e", "status": "ERROR", "error": "print timeout exceeded"}}), flush=True)
""",
            )
            rep_err_to = ea.run_probe("build", timeout=10, stop_on_runner=True, agy_bin=fake_err_to)
            self.assertEqual(rep_err_to["status"], "timeout")
            self.assertEqual(rep_err_to["result_error"], "print timeout exceeded")

    def test_main_suite_json_dispatches_all_cases(self):
        calls = []

        def fake_probe(prompt, *, fixture, model, timeout, stop_on_runner):
            calls.append((prompt, fixture, model, timeout, stop_on_runner))
            return {
                "prompt": prompt,
                "fixture": fixture,
                "model": model,
                "status": "completed",
                "exit_code": 0,
                "wall_seconds": 0.1,
                "inbox_snapshot_created": True,
                "session_start_injected": True,
                "stderr": "",
                "conversation_id": "c",
                "permission_mode": "always-proceed",
                "initial_system_messages": 3,
                "total_system_messages": 3,
                "skill_reads": [],
                "subagents": [],
                "tools": [],
                "result_status": "SUCCESS",
                "result_error": None,
                "duration_seconds": 0.1,
                "response_preview": "",
            }

        buf = io.StringIO()
        with mock.patch.object(ea, "run_probe", side_effect=fake_probe), \
                mock.patch("sys.stdout", buf):
            rc = ea.main(["--suite", "m2", "--json", "--full"])
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertEqual([d["label"] for d in data], ["m4_prompt", "lets_go", "go_gateless", "neg_explain"])
        self.assertTrue(all(c[1] == "realistic" and c[4] is False for c in calls))


if __name__ == "__main__":
    unittest.main()
