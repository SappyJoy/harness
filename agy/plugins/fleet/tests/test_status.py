import io
import os
import socket
import sys
import threading
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import fake  # noqa: E402
import fleet  # noqa: E402
import fleet_list  # noqa: E402
import status  # noqa: E402

BOX = """@gpu
0, 00000000:01:00.0, 2100, 16303
1, 00000000:02:00.0, 0, 16303
@apps
00000000:01:00.0,alice,2048
00000000:01:00.0,bob,40
00000000:01:00.0,bob,12
@mem
MemTotal:       127000000 kB
MemAvailable:   100000000 kB
@disk
/dev/sda1 1000000000 700000000 212000000 77% /home
"""
DOWN = {"rc": 255, "err": "ssh: connect to host 203.0.113.7 port 2222: Connection refused\n"}


def lines(hosts, *names):
    with fake.Sandbox(hosts):
        return {block[0].split(":")[0]: block for block in status.report(fleet_list.load(), names)}


class StatusTest(unittest.TestCase):
    def test_unconfigured_status_prints_setup_message_and_exits_zero(self):
        with fake.Sandbox(fleet=None) as box:
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = fleet.main(["status"])
        self.assertEqual(rc, 0)
        self.assertIn("~/.config/fleet/fleet.toml", buf.getvalue())
        self.assertIn(box.env["XDG_CONFIG_HOME"], buf.getvalue())
        self.assertIn("fleet.toml.example", buf.getvalue())

    def test_missing_explicit_fleet_list_exits_cleanly_without_traceback(self):
        with fake.Sandbox(fleet=None) as box:
            os.environ["FLEET_LIST"] = str(Path(box.tmp.name) / "nonexistent.toml")
            err = io.StringIO()
            with redirect_stderr(err):
                self.assertEqual(fleet.main(["status"]), 2)
                self.assertEqual(fleet.main(["connect", "x"]), 255)
        self.assertIn("fleet:", err.getvalue())
        self.assertNotIn("Traceback", err.getvalue())

    def test_a_machine_is_up_by_its_first_way_that_answers_with_gpus_ram_and_disk(self):
        [gpu] = lines({"gpu-jump": DOWN, "gpu-direct": {"out": BOX}}, "gpu-box").values()
        self.assertRegex(gpu[0], r"^gpu-box: up by gpu-direct \(files ok\), \d+\.\d s$")
        self.assertEqual(gpu[1], "  GPU0 13.9 of 15.9 GB free (alice 2.0 GB, bob 0.1 GB); GPU1 15.9 of 15.9 GB free")
        self.assertEqual(gpu[2], "  RAM 95.4 of 121.1 GB free; disk 202.2 GB free")
        self.assertEqual(gpu[3], "  gpu-jump (no files): down, ssh: connect to host 203.0.113.7 port 2222: Connection refused")

    def test_a_machine_with_every_way_down_is_down_with_each_reason(self):
        [gpu] = lines({"gpu-jump": DOWN}, "gpu-box").values()
        self.assertEqual(gpu[0], "gpu-box: down")
        self.assertIn("  gpu-direct (files ok): down, ssh: Could not resolve hostname gpu-direct", gpu)

    def test_a_lan_only_machine_off_its_lan_is_out_of_reach_within_a_few_seconds(self):
        t0 = time.monotonic()
        [node] = lines({"user@192.0.2.10": {"sleep": 30}}, "lan-node").values()
        self.assertLess(time.monotonic() - t0, 5)
        self.assertEqual(node[0], "lan-node: out of reach, LAN only (not on its network?)")
        self.assertIn("timed out", node[1])

    def test_each_machine_shows_as_it_answers_so_a_slow_way_holds_back_nothing(self):
        with fake.Sandbox({"gpu-jump": DOWN, "gpu-direct": {"out": BOX, "sleep": 5}, "user@192.0.2.10": {"sleep": 30}}):
            order = [block[0].split(":")[0] for block in status.report(fleet_list.load(), ["gpu-box", "lan-node"])]
        self.assertEqual(order, ["lan-node", "gpu-box"])

    def test_a_windows_machine_is_read_by_nvidia_smi_alone(self):
        [node] = lines({"user@192.0.2.10": {"out": "0, 00000000:01:00.0, 1024, 8192\n"}}, "lan-node").values()
        self.assertEqual(node[1], "  GPU0 7.0 of 8.0 GB free")

    def test_this_machine_is_read_here_and_one_with_no_way_says_so(self):
        found = lines({}, "laptop", "mac-mini")
        self.assertEqual(found["laptop"][0], "laptop: here")
        self.assertRegex("\n".join(found["laptop"][1:]), r"RAM [\d.]+ of [\d.]+ GB free; disk [\d.]+ GB free")
        self.assertEqual(found["mac-mini"], ["mac-mini: no way in yet"])

    def test_a_root_only_way_is_checked_by_its_ssh_banner_without_logging_in(self):
        for banner, expect in ((b"SSH-2.0-OpenSSH_9.6\r\n", "jump: up by jump (no files)"), (b"HTTP/1.1 400\r\n", "jump: down")):
            server = socket.create_server(("127.0.0.1", 0))
            port = server.getsockname()[1]

            def answer():
                conn, _ = server.accept()
                conn.sendall(banner)
                conn.close()

            threading.Thread(target=answer, daemon=True).start()
            [jump] = lines({"jump": {"G": {"hostname": "127.0.0.1", "port": port}}}, "jump").values()
            server.close()
            self.assertTrue(jump[0].startswith(expect), jump)

    def test_a_name_not_in_the_list_is_an_error(self):
        with fake.Sandbox():
            self.assertEqual(fleet.main(["status", "nosuch"]), 2)


if __name__ == "__main__":
    unittest.main()
