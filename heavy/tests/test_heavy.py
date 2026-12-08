"""Tests for `heavy` CLI, installer, and cgroup RAM-cap enforcement on throwaway jobs."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CANDIDATES = [os.environ.get("HEAVY", ""), str(ROOT / "heavy")]
HEAVY = next((c for c in CANDIDATES if c and os.access(c, os.X_OK)), None)
INSTALL_SH = ROOT / "install.sh"
# Never allocates more than 400 MB, whatever the cap: host RAM stays far from any limit.
HOG = "b=[]\nfor _ in range(40):\n    m=bytearray(10*2**20); m[::4096]=b'x'*len(m[::4096]); b.append(m)\nprint('survived')"


def run(*args, extra_env=None):
    with tempfile.TemporaryDirectory() as lock:  # never the real lock
        env = {**os.environ, "HEAVY_LOCK_DIR": lock, **(extra_env or {})}
        return subprocess.run([HEAVY, *args], capture_output=True, text=True, timeout=60, env=env)


@unittest.skipUnless(HEAVY, "heavy executable is missing")
class HeavyCliAndInstallTest(unittest.TestCase):
    def test_help_prints_usage_and_exits_zero(self):
        r = run("--help")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("heavy [-m SIZE] [-g]", r.stdout)

    def test_no_command_and_unknown_option_are_usage_errors(self):
        self.assertEqual(run().returncode, 2)
        self.assertEqual(run("--no-such-flag", "true").returncode, 2)

    def test_installer_copies_executable_into_isolated_home(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            home.mkdir()
            env = {**os.environ, "HOME": str(home)}
            env.pop("PREFIX", None)
            r = subprocess.run(["sh", str(INSTALL_SH)], capture_output=True, text=True, env=env, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)
            installed = home / ".local" / "bin" / "heavy"
            self.assertTrue(installed.is_file())
            self.assertTrue(os.access(installed, os.X_OK))
            check = subprocess.run([str(installed), "--help"], capture_output=True, text=True, env=env, timeout=15)
            self.assertEqual(check.returncode, 0, check.stderr)
            self.assertIn("heavy [-m SIZE] [-g]", check.stdout)


@unittest.skipUnless(HEAVY, "heavy executable is missing")
class HeavyScopeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        r = run("-m", "100M", "true")
        if r.returncode != 0:
            raise unittest.SkipTest(f"no systemd user scopes here: {r.stderr.strip()}")

    def test_job_under_the_cap_passes_through(self):
        r = run("-m", "300M", sys.executable, "-c", "print('hi')")
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "hi"))

    def test_dollar_signs_reach_the_job_as_typed(self):
        r = run("-m", "300M", "sh", "-c", "echo a$$b | grep -c '^a[0-9]*b$'; echo '$$x'")
        self.assertEqual(r.stdout.split(), ["1", "$$x"])

    def test_exit_code_is_kept(self):
        self.assertEqual(run("-m", "300M", "sh", "-c", "exit 3").returncode, 3)

    def test_hog_past_the_cap_dies_alone_and_is_reported(self):
        r = run("-m", "200M", sys.executable, "-c", HOG)
        self.assertNotIn("survived", r.stdout)
        self.assertEqual(r.returncode, 137)
        self.assertIn("killed for memory: cap 200M", r.stderr)

    def test_hog_under_a_bigger_cap_survives(self):
        r = run("-m", "1G", sys.executable, "-c", HOG)
        self.assertIn("survived", r.stdout)


if __name__ == "__main__":
    unittest.main()
