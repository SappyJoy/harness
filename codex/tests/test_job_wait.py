import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "plugins/milestone-flow/scripts/job_wait.py"
SPEC = importlib.util.spec_from_file_location("job_wait", SCRIPT)
WAIT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(WAIT)


class JobWaitTests(unittest.TestCase):
    def test_waits_for_background_process_and_prints_last_lines(self):
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "job.log"
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-c",
                    f"import time; open({str(log)!r}, 'w').write('l1\\nl2\\nl3\\nl4\\n'); time.sleep(0.15)",
                ]
            )
            try:
                res = subprocess.run(
                    [sys.executable, str(SCRIPT), str(proc.pid), str(log), "--lines", "2", "--every", "0.05"],
                    capture_output=True,
                    text=True,
                    timeout=10,
                    check=True,
                )
            finally:
                proc.wait(timeout=5)
            self.assertIn(f"Job {proc.pid} ended.", res.stdout)
            self.assertIn("l3\nl4\n", res.stdout)
            self.assertNotIn("l1\n", res.stdout)

    def test_detects_reused_pid_via_start_time_mismatch(self):
        me = os.getpid()
        real_start = WAIT.start_time(me)
        self.assertIsNotNone(real_start)
        self.assertTrue(WAIT.alive(me, real_start))
        self.assertFalse(WAIT.alive(me, "not-my-start-ticks"))

    def test_missing_log_fallback(self):
        with tempfile.TemporaryDirectory() as folder:
            missing = Path(folder) / "nope.log"
            self.assertIn("(no log at", WAIT.last_lines(missing, 5))


if __name__ == "__main__":
    unittest.main()
