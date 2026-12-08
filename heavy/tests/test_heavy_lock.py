"""heavy's machine lock on throwaway jobs: a temporary lock folder, a fake nvidia-smi first on
PATH, tiny RAM caps. Never touches the real GPU or the real lock."""
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from test_heavy import HEAVY

SLEEP = [sys.executable, "-c", "import time; time.sleep({})"]


@unittest.skipUnless(HEAVY, "heavy executable is missing")
class LockTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as lock:  # never the real lock
            r = subprocess.run([HEAVY, "-m", "100M", "true"], capture_output=True, timeout=60,
                               env={**os.environ, "HEAVY_LOCK_DIR": lock})
        if r.returncode != 0:
            raise unittest.SkipTest("no systemd user scopes here")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.gpu_users = self.tmp / "gpu_users"  # what the fake nvidia-smi prints
        fake = self.tmp / "bin" / "nvidia-smi"
        fake.parent.mkdir()
        fake.write_text(f"#!/bin/sh\ncat {self.gpu_users} 2>/dev/null\n")
        fake.chmod(0o755)
        self.env = {**os.environ, "HEAVY_LOCK_DIR": str(self.tmp / "lock"), "HEAVY_POLL": "0.2",
                    "PATH": f"{fake.parent}:{os.environ['PATH']}", "HEAVY_RAM_BUDGET_MB": "500",
                    "CLAUDE_CODE_SESSION_ID": "abcd1234ffff"}
        self.procs = []
        self.addCleanup(self._cleanup_procs)

    def _cleanup_procs(self):
        for p in self.procs:
            if p.poll() is None:
                p.kill()
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            for pipe in (p.stdout, p.stderr):
                if pipe is not None:
                    pipe.close()

    def start(self, *args, seconds=0):
        p = subprocess.Popen([HEAVY, *args, *[a.format(seconds) for a in SLEEP]] if seconds else [HEAVY, *args],
                             env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.procs.append(p)
        return p

    def leases(self):
        folder = self.tmp / "lock" / "leases"
        return sorted(folder.glob("*")) if folder.exists() else []

    def wait_for(self, cond, what, timeout=15):
        end = time.time() + timeout
        while time.time() < end:
            if cond():
                return
            time.sleep(0.1)
        self.fail(f"timed out: {what}")

    def test_second_gpu_job_waits_for_the_first_and_names_it(self):
        first = self.start("-m", "100M", "-g", seconds=3)
        self.wait_for(lambda: "state=held" in "".join(f.read_text() for f in self.leases()), "first holds")
        second = self.start("-m", "100M", "-g", "echo", "ran")
        out, err = second.communicate(timeout=30)
        self.assertEqual(out.strip(), "ran")
        self.assertIn("waiting, GPU held by", err)
        self.assertIn("abcd1234", err)
        self.assertIn("got the lock", err)
        self.assertEqual(first.wait(timeout=10), 0)
        self.assertEqual(self.leases(), [])

    def test_a_job_without_the_gpu_does_not_wait_for_it(self):
        self.start("-m", "100M", "-g", seconds=3)
        self.wait_for(self.leases, "first holds")
        out, err = self.start("-m", "100M", "echo", "ran").communicate(timeout=10)
        self.assertEqual((out.strip(), err), ("ran", ""))

    def test_ram_shares_add_up_to_the_budget(self):
        self.start("-m", "300M", seconds=3)
        self.wait_for(self.leases, "first holds")
        out, err = self.start("-m", "300M", "echo", "ran").communicate(timeout=30)
        self.assertEqual(out.strip(), "ran")
        self.assertIn("RAM share", err)

    def test_a_cap_over_the_budget_is_refused(self):
        r = subprocess.run([HEAVY, "-m", "900M", "true"], env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        self.assertIn("RAM budget", r.stderr)

    def test_a_holder_that_died_loses_its_lease(self):
        first = self.start("-m", "100M", "-g", seconds=60)
        self.wait_for(self.leases, "first holds")
        first.send_signal(signal.SIGKILL)  # no trap runs: the lease file stays behind
        first.wait()
        self.assertEqual(len(self.leases()), 1)
        out, err = self.start("-m", "100M", "-g", "echo", "ran").communicate(timeout=30)
        self.assertEqual((out.strip(), err), ("ran", ""))

    def test_a_gpu_process_outside_the_lock_makes_it_wait(self):
        outsider = subprocess.Popen(SLEEP[:2] + [SLEEP[2].format(60)])
        self.procs.append(outsider)
        self.gpu_users.write_text(f"{outsider.pid}, 5000\n")
        job = self.start("-m", "100M", "-g", "echo", "ran")
        self.wait_for(lambda: self.leases(), "job queued")
        time.sleep(1)
        self.assertIsNone(job.poll())
        self.gpu_users.write_text("")
        out, err = job.communicate(timeout=30)
        self.assertEqual(out.strip(), "ran")
        self.assertIn(f"outside the lock (pid {outsider.pid}, 5000 MB)", err)

    def test_a_small_outsider_is_ignored(self):
        self.gpu_users.write_text("999999, 20\n")
        out, err = self.start("-m", "100M", "-g", "echo", "ran").communicate(timeout=30)
        self.assertEqual((out.strip(), err), ("ran", ""))

    def test_a_process_of_a_lease_holder_is_not_an_outsider(self):
        pidfile = self.tmp / "pid"
        holder = self.start("-m", "100M", "sh", "-c", f"echo $$ >{pidfile}; sleep 3")
        self.wait_for(pidfile.exists, "holder runs")
        self.gpu_users.write_text(f"{pidfile.read_text().strip()}, 5000\n")
        out, err = self.start("-m", "100M", "-g", "echo", "ran").communicate(timeout=30)
        self.assertEqual((out.strip(), err), ("ran", ""))
        holder.wait(timeout=10)

    def test_heavy_inside_heavy_does_not_wait_for_itself(self):
        r = subprocess.run([HEAVY, "-m", "300M", "-g", HEAVY, "-m", "100M", "-g", "echo", "inner"],
                           env=self.env, capture_output=True, text=True, timeout=30)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "inner"))

    def test_a_nested_heavy_cannot_take_what_the_outer_job_does_not_hold(self):
        for inner in (["-m", "100M", "-g"], ["-m", "400M"]):
            r = subprocess.run([HEAVY, "-m", "200M", HEAVY, *inner, "echo", "inner"], env=self.env,
                               capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 2, inner)
            self.assertIn("cannot take more", r.stderr)

    def test_sizes_that_are_not_whole_are_refused_without_a_lease(self):
        for size in ("0.1G", "50%", "infinity", "0"):
            r = subprocess.run([HEAVY, "-m", size, "true"], env=self.env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 2, size)
        self.assertEqual(self.leases(), [])

    def test_a_ram_only_job_passes_a_gpu_job_stuck_on_an_outsider(self):
        self.gpu_users.write_text(f"{os.getpid()}, 5000\n")
        self.start("-m", "100M", "-g", "echo", "never")
        self.wait_for(self.leases, "gpu job queued")
        out, err = self.start("-m", "100M", "echo", "ran").communicate(timeout=30)
        self.assertEqual((out.strip(), err), ("ran", ""))

    def test_waiting_jobs_go_in_order(self):
        self.start("-m", "100M", "-g", seconds=2)
        self.wait_for(self.leases, "first holds")
        a = self.start("-m", "100M", "-g", "sh", "-c", f"date +%s.%N >{self.tmp}/a")
        time.sleep(0.5)
        b = self.start("-m", "100M", "-g", "sh", "-c", f"date +%s.%N >{self.tmp}/b")
        a.communicate(timeout=30), b.communicate(timeout=30)
        self.assertLess(float((self.tmp / "a").read_text()), float((self.tmp / "b").read_text()))


if __name__ == "__main__":
    unittest.main()
