import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import machine_lock  # noqa: E402

ME = os.getpid()
MY_START = machine_lock.stat_fields(ME)[19]


class MachineLockTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.lock = Path(tmp.name)
        (self.lock / "leases").mkdir()
        env = mock.patch.dict(os.environ, {"HEAVY_RAM_BUDGET_MB": "1000", "HEAVY_NVIDIA_SMI": "/nonexistent"})
        env.start()
        self.addCleanup(env.stop)

    def lease(self, name, pid=ME, start=MY_START, state="held", gpu=1, ram=200, cmd="train.py"):
        (self.lock / "leases" / name).write_text(
            f"pid={pid}\nstart={start}\nstate={state}\ngpu={gpu}\nram_mb={ram}\nproject=alpha\n"
            f"session=abcd1234\nsince=1000\ncmd={cmd}\n")

    def test_held_first_then_waiting_in_order_with_the_ram_held(self):
        self.lease("3-x", state="waiting", cmd="third")
        self.lease("1-x", cmd="first")
        self.lease("2-x", state="waiting", cmd="second", gpu=0)
        data = machine_lock.collect(self.lock)
        self.assertEqual([r["cmd"] for r in data["leases"]], ["first", "second", "third"])
        self.assertEqual(data["ram"], {"held_mb": 200, "budget_mb": 1000})
        first = data["leases"][0]
        self.assertEqual((first["project"], first["session"], first["since"], first["gpu"]), ("alpha", "abcd1234", 1000, True))

    def test_a_dead_or_reused_pid_is_not_shown(self):
        self.lease("1-x", start="1")  # same pid, other process
        self.lease("2-x", pid=2**22 + 5)  # above pid_max
        (self.lock / "leases" / "3-x").write_text("garbage")
        self.assertEqual(machine_lock.collect(self.lock)["leases"], [])

    def test_a_leftover_tmp_file_and_bad_env_numbers_are_harmless(self):
        self.lease("1-x")
        (self.lock / "leases" / "2-x.tmp").write_text((self.lock / "leases" / "1-x").read_text())
        with mock.patch.dict(os.environ, {"HEAVY_RAM_BUDGET_MB": "20G", "HEAVY_GPU_BUSY_MB": "x"}):
            data = machine_lock.collect(self.lock)
        self.assertEqual(len(data["leases"]), 1)
        self.assertGreater(data["ram"]["budget_mb"] + 1, 0)

    def test_no_lock_folder_is_an_empty_lock(self):
        self.assertEqual(machine_lock.collect(self.lock / "nope")["leases"], [])

    def test_outsiders_are_big_gpu_processes_no_lease_started(self):
        smi = f"{ME}, 5000, /usr/bin/python\n4194309, 5000, /usr/bin/serve\n{os.getppid()}, 20, small\n{os.getppid()}, 4000, shell\n"
        found = machine_lock.outsiders({ME}, smi)
        self.assertEqual([(o["name"], o["mb"]) for o in found], [("serve", 5000), ("shell", 4000)])
        self.assertEqual(machine_lock.outsiders({os.getppid(), ME}, smi)[0]["name"], "serve")
        self.assertEqual(machine_lock.outsiders(set(), "no, numbers\n\n"), [])

    def test_a_missing_nvidia_smi_means_no_outsiders(self):
        self.assertEqual(machine_lock.collect(self.lock)["outsiders"], [])


if __name__ == "__main__":
    unittest.main()
