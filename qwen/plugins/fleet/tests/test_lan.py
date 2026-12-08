import re
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import fake  # noqa: E402
import fleet_list  # noqa: E402
import lan  # noqa: E402
import status  # noqa: E402

KEY = "ssh-ed25519 AAAALANNODE"
LAN_NODE = """
[machines.lan-node]
os = "windows"
for = "inference on a LAN whose addresses change"
lan_only = true
host_key = "ssh-ed25519 AAAALANNODE lan-node's own"
addresses = ["127.0.0.57", "127.0.0.58"]
serves = [
  {{ name = "model-api", port = {matcher}, request = "POST /decide", body = "{body}", log = 'C:\\x\\server.log' }},
  {{ name = "planner-api", port = {planner}, request = "GET /health", model_key = "solver" }},
]
ways = [{{ ssh = "user@lan-node", files = true }}]
"""


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Listeners:
    """ssh ports that take connections on these loopback addresses (the key comes from the fake keyscan)."""

    def __init__(self, port, *addresses):
        self.socks = [socket.create_server((a, port)) for a in addresses]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        for s in self.socks:
            s.close()


def sandbox(hosts, matcher=1, planner=1, body="/nonexistent.json"):
    box = fake.Sandbox(hosts, fleet=LAN_NODE.format(matcher=matcher, planner=planner, body=body))
    box.env["FLEET_LAN_PORT"] = str(free_port())
    return box


def lan_node():
    return fleet_list.load().machines[0]


class FindTest(unittest.TestCase):
    def test_found_where_it_was_seen_by_its_own_key_and_remembered(self):
        with sandbox({"127.0.0.58": {"key": KEY}}) as box, Listeners(int(box.env["FLEET_LAN_PORT"]), "127.0.0.58"):
            self.assertEqual(lan.find(lan_node())[0], "127.0.0.58")
            self.assertEqual(lan.remembered(), {"lan-node": "127.0.0.58"})

    def test_a_new_address_on_its_network_is_found_by_its_key(self):
        with sandbox({"127.0.0.99": {"key": KEY}}) as box, Listeners(int(box.env["FLEET_LAN_PORT"]), "127.0.0.99"), \
                mock.patch.object(lan, "local_addresses", return_value={"127.0.0.5"}):
            address, looked = lan.find(lan_node())
        self.assertEqual(address, "127.0.0.99")
        self.assertIn("swept 127.0.0.0/24", looked)

    def test_another_machine_on_its_address_is_not_it(self):
        with sandbox({"127.0.0.57": {"key": "ssh-ed25519 AAAAOTHER"}}) as box, \
                Listeners(int(box.env["FLEET_LAN_PORT"]), "127.0.0.57"), \
                mock.patch.object(lan, "local_addresses", return_value={"127.0.0.5"}):
            self.assertIsNone(lan.find(lan_node())[0])

    def test_off_its_network_nothing_is_swept_and_it_says_so_at_once(self):
        fleet = LAN_NODE.replace('["127.0.0.57", "127.0.0.58"]', '["127.0.1.57"]')
        with fake.Sandbox({}, fleet=fleet.format(matcher=1, planner=1, body="")), \
                mock.patch.object(lan, "local_addresses", return_value={"127.0.0.5"}), \
                mock.patch.object(lan, "matching", wraps=lan.matching) as tried:
            t0 = time.monotonic()
            address, looked = lan.find(lan_node())
        self.assertIsNone(address)
        self.assertLess(time.monotonic() - t0, 3)
        self.assertEqual(looked, "tried 127.0.1.57; this machine is on none of their networks")
        self.assertEqual([c.args[1] for c in tried.call_args_list], [["127.0.1.57"], []])

    def test_connect_off_its_lan_fails_like_ssh_and_says_why_even_with_stderr_hidden(self):
        fleet = LAN_NODE.replace('["127.0.0.57", "127.0.0.58"]', '["127.0.1.57"]').format(matcher=1, planner=1, body="")
        script = str(fake.SCRIPTS / "fleet.py")
        with fake.Sandbox({}, fleet=fleet) as box:
            shown = subprocess.run([sys.executable, script, "connect", "lan-node"], env=box.env, capture_output=True, text=True)
            hidden = subprocess.run([sys.executable, script, "connect", "lan-node"], env=box.env, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
        self.assertEqual((shown.returncode, shown.stdout), (255, ""))
        self.assertIn("fleet: lan-node is not on this network (tried 127.0.1.57", shown.stderr)
        self.assertEqual((hidden.returncode, hidden.stdout), (255, b""))

    def test_connect_keeps_an_idle_session_open_and_a_refused_connect_says_why(self):
        timeouts, said = [], []
        with sandbox({}) as box, Listeners(int(box.env["FLEET_LAN_PORT"]), "127.0.0.57"), \
                mock.patch.object(lan, "find", return_value=("127.0.0.57", "")), \
                mock.patch.object(lan, "relay", side_effect=lambda s: timeouts.append(s.gettimeout())):
            self.assertEqual(lan.connect(lan_node()), 0)
        self.assertEqual(timeouts, [None])
        with sandbox({}), mock.patch.object(lan, "find", return_value=("127.0.0.57", "")), \
                mock.patch.object(lan, "say", side_effect=said.append):
            self.assertEqual(lan.connect(lan_node()), 255)
        self.assertIn("fleet: lan-node at 127.0.0.57: ", said[0])

    def test_the_ssh_config_block_finds_it_by_name_and_checks_its_key(self):
        with sandbox({}):
            fleet = fleet_list.load()
            block = lan.ssh_config(fleet, "/x/fleet.py")
            self.assertEqual(lan.known_hosts(fleet), "lan-node ssh-ed25519 AAAALANNODE lan-node's own\n")
        self.assertIn("Host lan-node\n\tUser user\n\tHostKeyAlias lan-node\n\tStrictHostKeyChecking yes\n", block)
        self.assertIn(f"\tKnownHostsCommand {sys.executable} /x/fleet.py known-hosts\n", block)
        self.assertIn(f"\tProxyCommand {sys.executable} /x/fleet.py connect lan-node\n", block)


class Quick(ThreadingHTTPServer):
    def server_bind(self):
        socketserver.TCPServer.server_bind(self)


class Server:
    """A stdlib HTTP server on 127.0.0.57 that sleeps `delay` per request and counts them."""

    def __init__(self, port, delay=0.0, reply=b"{}", status_code=200):
        self.count, self.bodies = 0, []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def answer(self):
                outer.count += 1
                outer.bodies.append(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
                time.sleep(delay)
                self.send_response(status_code)
                self.send_header("Content-Length", str(len(reply)))
                self.end_headers()
                self.wfile.write(reply)

            do_GET = do_POST = answer

            def log_message(self, *args):
                pass

        self.httpd = Quick(("127.0.0.57", port), Handler)
        threading.Thread(target=self.httpd.serve_forever, args=(0.05,), daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


WINDOWS = "0, 00000000:01:00.0, 1024, 8192\n@model model-api\nloading model-small (demo/model) on cuda ...\n"


class StatusTest(unittest.TestCase):
    def test_it_shows_what_serves_with_the_model_and_the_round_trip_of_20_real_requests(self):
        body = Path(tempfile.mkdtemp()) / "request.json"
        body.write_text('{"views": 3}')
        matcher, planner = Server(free_port(), delay=0.05), Server(free_port(), reply=b'{"status": "up", "solver": "planner-v2"}')
        hosts = {"user@lan-node": {"out": WINDOWS}, "127.0.0.57": {"key": KEY}}
        try:
            with sandbox(hosts, matcher.httpd.server_address[1], planner.httpd.server_address[1], body) as box, \
                    Listeners(int(box.env["FLEET_LAN_PORT"]), "127.0.0.57"):
                [block] = status.report(fleet_list.load())
        finally:
            matcher.close()
            planner.close()
        self.assertRegex(block[0], r"^lan-node: up by user@lan-node at 127\.0\.0\.57 \(files ok\), \d+\.\d s$")
        self.assertEqual(block[1], "  GPU0 7.0 of 8.0 GB free")
        line = re.match(r"  model-api on \d+: model-small, (\d+) ms median, (\d+) ms p90 of 20$", block[2])
        self.assertTrue(line, block[2])
        self.assertTrue(50 <= int(line[1]) <= int(line[2]) < 300, block[2])
        self.assertEqual((matcher.count, set(matcher.bodies)), (20, {b'{"views": 3}'}))
        self.assertRegex(block[3], r"^  planner-api on \d+: planner-v2, \d+ ms median, \d+ ms p90 of 20$")

    def test_a_service_that_is_down_or_refuses_says_so(self):
        refusing = Server(free_port(), status_code=501)
        hosts = {"user@lan-node": {"out": ""}, "127.0.0.57": {"key": KEY}}
        try:
            with sandbox(hosts, refusing.httpd.server_address[1], free_port()) as box, \
                    Listeners(int(box.env["FLEET_LAN_PORT"]), "127.0.0.57"):
                [block] = status.report(fleet_list.load())
        finally:
            refusing.close()
        self.assertRegex(block[-2], r"^  model-api on \d+: answers 501, not its real request: no /nonexistent.json here, "
                                    r"\d+ ms median, \d+ ms p90 of 20$")
        self.assertRegex(block[-1], r"^  planner-api on \d+: down, .*refused")

    def test_off_its_lan_it_is_out_of_reach_within_5_s_without_trying_ssh(self):
        with sandbox({"user@lan-node": {"sleep": 30}}), mock.patch.object(lan, "local_addresses", return_value=set()):
            t0 = time.monotonic()
            [block] = status.report(fleet_list.load())
        self.assertLess(time.monotonic() - t0, 5)
        self.assertEqual(block, ["lan-node: out of reach, LAN only (tried 127.0.0.57, 127.0.0.58; "
                                 "this machine is on none of their networks)"])

    def test_without_its_ssh_block_here_the_way_says_how_to_add_it(self):
        hosts = {"user@lan-node": {"rc": 255, "err": "ssh: Could not resolve hostname lan-node: Name or service not known\n"},
                 "127.0.0.57": {"key": KEY}}
        with sandbox(hosts) as box, Listeners(int(box.env["FLEET_LAN_PORT"]), "127.0.0.57"):
            [block] = status.report(fleet_list.load())
        self.assertEqual(block[0], "lan-node: on the LAN at 127.0.0.57, no ssh")
        self.assertIn("add `fleet.py ssh-config` to ~/.ssh/config", block[1])

    def test_the_probe_reads_each_services_log_for_its_model(self):
        serves = [fleet_list.Service("api", 1, log="C:\\x\\server.log"), fleet_list.Service("b", 2)]
        way = fleet_list.Way("user@lan-node")
        with mock.patch.object(status, "run") as run:
            status.ssh_probe(way, "windows", True, serves)
            status.ssh_probe(way, "windows", True, serves[1:])
        # one cmd line, the same in cmd and in PowerShell: no quotes inside
        self.assertEqual(run.call_args_list[0].args[0][-1],
                         f'cmd /d /c "{status.WINDOWS} & echo @model api & findstr /b loading C:\\x\\server.log"')
        self.assertEqual(run.call_args_list[1].args[0][-1], f'cmd /d /c "{status.WINDOWS}"')
        self.assertIn("grep '^loading ' ~/x.log", status.model_logs([fleet_list.Service("api", 1, log="~/x.log")], "macos"))
        self.assertEqual(status.models("@gpu\n@model api\nloading: 12%\nloading m-1 (r) on cuda\nloading the finder f\n"),
                         {"api": "m-1"})


if __name__ == "__main__":
    unittest.main()
