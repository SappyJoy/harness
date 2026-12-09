import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "plugins/milestone-flow/scripts/machine_lock.py"
SPEC = importlib.util.spec_from_file_location("machine_lock", SCRIPT)
LOCK = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(LOCK)


class MachineLockTests(unittest.TestCase):
    def test_parses_live_leases_ordered_held_first_and_drops_stale(self):
        with tempfile.TemporaryDirectory() as folder:
            lock_root = Path(folder)
            leases_dir = lock_root / "leases"
            leases_dir.mkdir()
            pid = os.getpid()
            start = LOCK.stat_fields(pid)[19]

            (leases_dir / "002-wait").write_text(
                f"pid={pid}\nstart={start}\nstate=waiting\ngpu=1\nram_mb=4096\nproject=demo\nsession=s2\nsince=2\ncmd=train2\n",
                encoding="utf-8",
            )
            (leases_dir / "001-held").write_text(
                f"pid={pid}\nstart={start}\nstate=held\ngpu=1\nram_mb=2048\nproject=demo\nsession=s1\nsince=1\ncmd=train1\n",
                encoding="utf-8",
            )
            (leases_dir / "003-stale").write_text(
                f"pid={pid}\nstart=wrong-start\nstate=held\ngpu=0\nram_mb=1024\nproject=old\nsession=s3\nsince=3\ncmd=old\n",
                encoding="utf-8",
            )
            (leases_dir / "004-ignore.tmp").write_text("pid=1\n", encoding="utf-8")

            rows = LOCK.leases(lock_root)
            self.assertEqual([r["session"] for r in rows], ["s1", "s2"])
            self.assertTrue(rows[0]["gpu"])
            self.assertEqual(rows[0]["ram_mb"], 2048)

    def test_outsiders_filters_held_pids_and_small_gpu_allocations(self):
        me = os.getpid()
        smi = f"{me}, 1200, python3\n99999999, 500, rogue_gpu\n99999998, 50, tiny_xorg\n"
        out = LOCK.outsiders({me}, smi_text=smi)
        self.assertEqual(out, [{"pid": 99999999, "mb": 500, "name": "rogue_gpu"}])

    def test_cli_json_and_text_output(self):
        with tempfile.TemporaryDirectory() as folder:
            env = os.environ.copy()
            env["HEAVY_LOCK_DIR"] = folder
            env["HEAVY_NVIDIA_SMI"] = "/nonexistent-nvidia-smi"
            res_json = subprocess.run(
                [sys.executable, str(SCRIPT), "--json"],
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            data = json.loads(res_json.stdout)
            self.assertEqual(data["leases"], [])
            self.assertEqual(data["outsiders"], [])
            self.assertIn("budget_mb", data["ram"])

            res_txt = subprocess.run(
                [sys.executable, str(SCRIPT)],
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertIn("RAM 0 of", res_txt.stdout)


if __name__ == "__main__":
    unittest.main()
