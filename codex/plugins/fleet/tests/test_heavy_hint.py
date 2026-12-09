import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "heavy_hint.py"


def _run_hint(payload: dict, *, with_heavy: bool = True):
    with tempfile.TemporaryDirectory() as folder:
        bin_dir = Path(folder) / "bin"
        bin_dir.mkdir()
        if with_heavy:
            for name in ("heavy", "nvidia-smi"):
                exe = bin_dir / name
                exe.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
                exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
        env = os.environ.copy()
        env["HOME"] = folder
        env["PATH"] = str(bin_dir) if with_heavy else str(bin_dir)
        proc = subprocess.run(
            [sys.executable, str(SCRIPT)],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            env=env,
            check=True,
        )
    return json.loads(proc.stdout)["hookSpecificOutput"] if proc.stdout.strip() else None


class HeavyHintTests(unittest.TestCase):
    def test_injects_for_session_start_and_execution_runner(self):
        ss = _run_hint({"hook_event_name": "SessionStart"})
        self.assertIsNotNone(ss)
        self.assertEqual(ss["hookEventName"], "SessionStart")
        self.assertIn("heavy -g", ss["additionalContext"])

        runner = _run_hint({"hook_event_name": "SubagentStart", "agent_type": "milestone-runner"})
        self.assertIsNotNone(runner)
        self.assertEqual(runner["hookEventName"], "SubagentStart")

        unnamed = _run_hint({"hook_event_name": "SubagentStart"})
        self.assertIsNotNone(unnamed)

    def test_skips_readonly_and_research_subagents(self):
        for role in ("milestone-evaluator", "milestone-reviewer", "think-context", "think-research", "research"):
            self.assertIsNone(
                _run_hint({"hook_event_name": "SubagentStart", "agent_type": role}),
                f"expected silence for {role}",
            )

    def test_silent_when_heavy_or_gpu_absent_or_other_event(self):
        self.assertIsNone(_run_hint({"hook_event_name": "SessionStart"}, with_heavy=False))
        self.assertIsNone(_run_hint({"hook_event_name": "PostToolUse"}))


if __name__ == "__main__":
    unittest.main()
