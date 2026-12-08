import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import job_wait  # noqa: E402

# A fake runner: it starts a short job that outlives it, and hands back with its PID and log,
# as the M68 rework's runner had to (its job ran on after it ended).
FAKE_RUNNER = r"""
import subprocess, sys
log = sys.argv[1]
job = subprocess.Popen(["sh", "-c", "echo step 1; sleep 2; echo step 2; echo all done"],
                       stdout=open(log, "w"), stderr=subprocess.STDOUT, start_new_session=True)
print(f"Status: waiting on a job\nRepeat 4 of the trial still runs.\nJob: {job.pid} {log}\n"
      "Inbox: none\nWaiting on you: none")
"""
JOB_LINE = re.compile(r"^Job:\s*(\d+)\s+(\S+)", re.M)


def wait(pid, log, *extra):
    return subprocess.run([sys.executable, str(SCRIPTS / "job_wait.py"), str(pid), str(log),
                           "--every", "0.2", *extra], capture_output=True, text=True, timeout=30)


class JobWaitTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def runner_report(self):
        out = subprocess.run([sys.executable, "-c", FAKE_RUNNER, str(self.dir / "job.out")],
                             capture_output=True, text=True, check=True).stdout
        m = JOB_LINE.search(out)
        self.assertIsNotNone(m, out)
        return out, int(m.group(1)), m.group(2)

    def test_the_wait_ends_when_the_job_does_and_passes_its_last_lines(self):
        _, pid, log = self.runner_report()
        start = time.monotonic()
        p = wait(pid, log, "--lines", "2")
        self.assertGreater(time.monotonic() - start, 1.0)  # it waited for the job
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn(f"Job {pid} ended", p.stdout)
        self.assertIn("step 2\nall done", p.stdout)
        self.assertNotIn("step 1", p.stdout)

    def test_a_job_already_gone_returns_at_once(self):
        log = self.dir / "old.out"
        log.write_text("finished\n")
        done = subprocess.Popen(["true"])
        done.wait()
        start = time.monotonic()
        p = wait(done.pid, log)
        self.assertLess(time.monotonic() - start, 5)
        self.assertIn("finished", p.stdout)

    def test_a_pid_taken_over_by_another_process_counts_as_ended(self):
        job = subprocess.Popen(["sleep", "30"])
        self.addCleanup(job.wait)
        self.addCleanup(job.kill)
        started = job_wait.start_time(job.pid)
        self.assertIsNotNone(started)
        self.assertTrue(job_wait.alive(job.pid, started))
        # the same PID with another start time is another process: the job is gone
        self.assertFalse(job_wait.alive(job.pid, str(int(started) + 1)))

    def test_a_pid_reused_by_another_users_process_counts_as_ended(self):
        # PID 1 is root's: kill(1, 0) is refused, yet its start time is readable
        try:
            os.kill(1, 0)
            self.skipTest("PID 1 is ours here (root, or a PID namespace)")
        except PermissionError:
            pass
        if job_wait.start_time(1) is None:
            self.skipTest("/proc hides other users' processes")
        self.assertTrue(job_wait.alive(1))
        self.assertTrue(job_wait.alive(1, job_wait.start_time(1)))
        self.assertFalse(job_wait.alive(1, "-1"))

    def test_the_wait_ends_when_the_pid_is_reused_at_once(self):
        log = self.dir / "reused.out"
        log.write_text("the job's output\n")
        # this very process stands for the PID: it lives on, but its start time changes after
        # the first look, as if the job ended and a new process took the PID
        times = iter(["100", "200"])
        argv = ["job_wait.py", str(os.getpid()), str(log), "--every", "0.05"]
        with mock.patch.object(job_wait, "start_time", lambda pid: next(times, "200")), \
                mock.patch.object(sys, "argv", argv), mock.patch("sys.stdout") as out:
            start = time.monotonic()
            job_wait.main()
        self.assertLess(time.monotonic() - start, 5)
        printed = "".join(c.args[0] for c in out.write.call_args_list)
        self.assertIn(f"Job {os.getpid()} ended", printed)
        self.assertIn("the job's output", printed)

    def test_a_missing_log_is_said(self):
        done = subprocess.Popen(["true"])
        done.wait()
        p = wait(done.pid, self.dir / "none.out")
        self.assertEqual(p.returncode, 0)
        self.assertIn("no log", p.stdout)

    def test_the_stop_hook_lets_the_runner_hand_back(self):
        report, pid, log = self.runner_report()
        event = {"hook_event_name": "SubagentStop", "agent_type": "milestone-flow:runner",
                 "cwd": str(self.dir), "last_assistant_message": report}
        hook = subprocess.run([sys.executable, str(SCRIPTS / "runner_stop.py")], input=json.dumps(event),
                              capture_output=True, text=True)
        self.assertEqual(hook.stdout, "")
        wait(pid, log)  # leave no job behind


if __name__ == "__main__":
    unittest.main()
