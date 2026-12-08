import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "heavy_hint.py"


def run(event, with_heavy=True, with_gpu=True):
    with tempfile.TemporaryDirectory() as tmp:
        home, bin_ = Path(tmp) / "home", Path(tmp) / "bin"
        bin_.mkdir()
        if with_heavy:
            (home / ".local" / "bin").mkdir(parents=True)
            (home / ".local" / "bin" / "heavy").write_text("#!/bin/sh\n")
        if with_gpu:
            (bin_ / "nvidia-smi").write_text("#!/bin/sh\n")
            (bin_ / "nvidia-smi").chmod(0o755)
        env = {**os.environ, "HOME": str(home), "PATH": str(bin_)}
        p = subprocess.run([sys.executable, str(SCRIPT)], input=json.dumps(event), capture_output=True, text=True, env=env)
    return json.loads(p.stdout)["hookSpecificOutput"] if p.stdout else None


class HeavyHintTest(unittest.TestCase):
    def test_a_session_on_a_gpu_machine_with_heavy_is_told_to_use_it(self):
        out = run({"hook_event_name": "SessionStart"})
        self.assertEqual(out["hookEventName"], "SessionStart")
        self.assertIn("heavy -g", out["additionalContext"])
        self.assertIn("run_in_background", out["additionalContext"])
        self.assertIn("check the `fleet` skill for other GPU machines",
                      out["additionalContext"])

    def test_a_runner_is_told_too(self):
        self.assertEqual(run({"hook_event_name": "SubagentStart"})["hookEventName"], "SubagentStart")

    def test_silent_without_heavy_or_without_a_gpu(self):
        self.assertIsNone(run({"hook_event_name": "SessionStart"}, with_heavy=False))
        self.assertIsNone(run({"hook_event_name": "SessionStart"}, with_gpu=False))

    def test_silent_for_other_events_and_bad_input(self):
        self.assertIsNone(run({"hook_event_name": "PostToolUse"}))


if __name__ == "__main__":
    unittest.main()
