import json
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

DEMO = Path(__file__).resolve().parents[1] / "plugins/milestone-flow/skills" / "gate" / "demo.sh"


def runs(tool):
    """Whether a tool is there and can start: a shim on PATH may point at a binary this libc can't run."""
    if not shutil.which(tool):
        return False
    try:
        return subprocess.run([tool, "--version"], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


CAN_RECORD = runs("asciinema")
CAN_GIF = CAN_RECORD and runs("agg")


class DemoTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.bin = self.dir / "bin"
        self.bin.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def run_demo(self, *args, path=None):
        env = dict(os.environ, PATH=path or os.environ["PATH"])
        return subprocess.run(
            ["sh", str(DEMO), *args], capture_output=True, text=True, env=env, timeout=120
        )

    def script(self, body):
        path = self.dir / "demo's script.sh"
        path.write_text(body)
        return path

    def fake(self, name, body):
        path = self.bin / name
        path.write_text("#!/bin/sh\n" + body)
        path.chmod(path.stat().st_mode | stat.S_IEXEC)

    def lean_path(self):
        """A PATH with the fake tools first and none of the real ones."""
        return f"{self.bin}:/usr/bin:/bin"

    @unittest.skipUnless(CAN_RECORD, "needs asciinema")
    def test_a_script_is_recorded_at_the_size_asked_for(self):
        script = self.script('echo "$(tput cols)x$(tput lines)"; echo "café"; sleep 1\n')
        out = self.dir / "demo.cast"
        result = self.run_demo("rec", str(out), str(script), "80x20")
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = out.read_text().splitlines()
        header = json.loads(lines[0])
        self.assertEqual((header["version"], header["width"], header["height"]), (2, 80, 20))
        shown = "".join(json.loads(line)[2] for line in lines[1:] if json.loads(line)[1] == "o")
        self.assertIn("80x20", shown)
        self.assertIn("café", shown)

    @unittest.skipUnless(CAN_RECORD, "needs asciinema")
    def test_a_failing_script_fails_the_recording(self):
        script = self.script("exit 3\n")
        result = self.run_demo("rec", str(self.dir / "demo.cast"), str(script))
        self.assertEqual(result.returncode, 3)

    @unittest.skipUnless(CAN_GIF, "needs asciinema and an agg that runs")
    def test_a_recording_becomes_a_small_gif(self):
        script = self.script("echo hello; sleep 1; echo world\n")
        cast = self.dir / "demo.cast"
        self.run_demo("rec", str(cast), str(script))
        gif = self.dir / "demo.gif"
        result = self.run_demo("gif", str(cast), str(gif))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(gif.read_bytes().startswith(b"GIF89a"))
        self.assertLess(gif.stat().st_size, 2_000_000)

    def test_a_big_gif_is_made_again_at_a_lower_frame_rate(self):
        cast = self.dir / "demo.cast"
        cast.write_text("{}\n")
        # 3 MB at 20 and 12 frames a second, 1 KB at 8
        self.fake(
            "agg",
            'while [ $# -gt 2 ]; do [ "$1" = --fps-cap ] && fps=$2; shift; done\n'
            'if [ "$fps" = 8 ]; then head -c 1000 /dev/zero >"$2"; '
            'else head -c 3000000 /dev/zero >"$2"; fi\n'
            'echo "$fps" >>"$2.rates"\n',
        )
        gif = self.dir / "demo.gif"
        result = self.run_demo("gif", str(cast), str(gif), path=self.lean_path())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(gif.stat().st_size, 1000)
        self.assertEqual((self.dir / "demo.gif.rates").read_text().split(), ["20", "12", "8"])

    def test_a_gif_that_stays_too_big_is_an_error(self):
        cast = self.dir / "demo.cast"
        cast.write_text("{}\n")
        self.fake("agg", 'eval "out=\\${$#}"; head -c 3000000 /dev/zero >"$out"\n')
        result = self.run_demo("gif", str(cast), str(self.dir / "demo.gif"), path=self.lean_path())
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("over 2 MB", result.stderr)
        self.assertFalse((self.dir / "demo.gif").exists())

    def test_a_missing_tool_says_what_to_install(self):
        script = self.script("true\n")
        result = self.run_demo("rec", str(self.dir / "x.cast"), str(script), path="/usr/bin:/bin")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("asciinema isn't installed", result.stderr)
        cast = self.dir / "x.cast"
        cast.write_text("{}\n")
        result = self.run_demo("gif", str(cast), str(self.dir / "x.gif"), path="/usr/bin:/bin")
        self.assertIn("agg isn't installed", result.stderr)

    def test_bad_arguments_print_the_usage(self):
        for args in ([], ["play"], ["rec", "only-one"], ["gif", "a.cast"]):
            result = self.run_demo(*args, path=self.lean_path())
            self.assertNotEqual(result.returncode, 0, args)
            self.assertIn("usage: demo.sh", result.stderr)


if __name__ == "__main__":
    unittest.main()
