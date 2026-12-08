"""The `Host` block `fleet.py ssh-config` prints, with the real OpenSSH: a throwaway sshd on
127.0.0.57 plays the LAN machine, and `ssh -F <block>` reaches it by name (login, scp, sftp,
a service on its 127.0.0.1 through `fleet status`'s tunnel); a wrong key is refused."""
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import fleet_list  # noqa: E402
import services  # noqa: E402

FLEET = Path(__file__).resolve().parents[1] / "scripts" / "fleet.py"
SSHD = shutil.which("sshd") or "/usr/sbin/sshd"
NEEDS = [SSHD, shutil.which("ssh"), shutil.which("scp"), shutil.which("sftp"), shutil.which("ssh-keyscan")]
SFTP_SERVER = next((p for p in ("/usr/lib/openssh/sftp-server", "/usr/libexec/openssh/sftp-server",
                                "/usr/lib/ssh/sftp-server", "/usr/libexec/sftp-server") if os.path.exists(p)), "")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@unittest.skipUnless(all(p and os.access(p, os.X_OK) for p in NEEDS) and SFTP_SERVER, "needs OpenSSH's sshd and client")
class SshBlockTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        d = Path(cls.tmp.name)
        for name in ("host", "other", "id"):
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(d / name)], check=True)
        (d / "authorized_keys").write_text((d / "id.pub").read_text())
        cls.port = free_port()
        (d / "sshd_config").write_text(
            f"Port {cls.port}\nListenAddress 127.0.0.57\nHostKey {d / 'host'}\nPidFile {d / 'sshd.pid'}\n"
            f"AuthorizedKeysFile {d / 'authorized_keys'}\nUsePAM no\nStrictModes no\nPasswordAuthentication no\n"
            f"Subsystem sftp {SFTP_SERVER}\n")
        cls.sshd = subprocess.Popen([SSHD, "-D", "-e", "-f", str(d / "sshd_config")],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        end = time.monotonic() + 10
        while time.monotonic() < end:
            try:
                socket.create_connection(("127.0.0.57", cls.port), 1).close()
                break
            except OSError:
                time.sleep(0.1)
        cls.d = d

    @classmethod
    def tearDownClass(cls):
        cls.sshd.kill()
        cls.sshd.wait()
        cls.tmp.cleanup()

    def config(self, key_file="host", addresses='["127.0.0.58", "127.0.0.57"]'):
        """The fleet list and the ssh config: the printed block, then this test's own identity."""
        d = self.d
        user = os.environ.get("USER") or subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip()
        key = " ".join((d / f"{key_file}.pub").read_text().split()[:2])
        serves = f'serves = [{{ name = "web", port = {self.web}, local = true }}]\n' if hasattr(self, "web") else ""
        (d / "fleet.toml").write_text(
            f'[machines.lan-node]\nos = "linux"\nlan_only = true\nhost_key = "{key}"\naddresses = {addresses}\n'
            f'{serves}ways = [{{ ssh = "{user}@lan-node", files = true }}]\n')
        env = {**os.environ, "FLEET_LIST": str(d / "fleet.toml"), "FLEET_CACHE": str(d / "cache"),
               "FLEET_LAN_PORT": str(self.port)}
        block = subprocess.run([sys.executable, str(FLEET), "ssh-config"], env=env, capture_output=True,
                               text=True, check=True).stdout
        (d / "ssh_config").write_text(
            block + f"\nHost *\n\tIdentityFile {d / 'id'}\n\tIdentitiesOnly yes\n\tIdentityAgent none\n"
            f"\tUserKnownHostsFile /dev/null\n\tGlobalKnownHostsFile /dev/null\n\tBatchMode yes\n\tControlMaster no\n")
        return env

    def ssh(self, env, *args):
        return subprocess.run(["ssh", "-F", str(self.d / "ssh_config"), *args], env=env, capture_output=True,
                              text=True, timeout=30)

    def test_ssh_scp_and_sftp_reach_it_by_name_on_whatever_address_it_has(self):
        env = self.config()
        done = self.ssh(env, "lan-node", "echo", "hello from lan-node")
        self.assertEqual((done.returncode, done.stdout), (0, "hello from lan-node\n"), done.stderr)
        src, dst = self.d / "payload", self.d / "copied"
        src.write_text("files over the LAN")
        cfg = ["-F", str(self.d / "ssh_config")]
        subprocess.run(["scp", "-q", *cfg, str(src), f"lan-node:{dst}"], env=env, check=True, timeout=30)
        self.assertEqual(dst.read_text(), "files over the LAN")
        got = self.d / "fetched"
        sftp = subprocess.run(["sftp", *cfg, "-q", "-b", "-", "lan-node"], input=f"get {dst} {got}\n", env=env,
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(sftp.returncode, 0, sftp.stderr)
        self.assertEqual(got.read_text(), "files over the LAN")

    def test_a_machine_with_another_key_is_not_it(self):
        env = self.config(key_file="other")
        done = self.ssh(env, "lan-node", "true")
        self.assertEqual(done.returncode, 255)
        self.assertIn("fleet: lan-node is not on this network", done.stderr)

    def test_a_service_on_its_loopback_is_timed_through_an_ssh_tunnel(self):
        class Health(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, *args):
                pass

        httpd = HTTPServer(("127.0.0.1", 0), Health)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.web = httpd.server_address[1]
        try:
            env = self.config()
            wrapper = self.d / "bin" / "ssh"  # services.tunnel's plain `ssh`, reading this test's config
            wrapper.parent.mkdir(exist_ok=True)
            wrapper.write_text(f'#!/bin/sh\nexec {shutil.which("ssh")} -F {self.d / "ssh_config"} "$@"\n')
            wrapper.chmod(0o755)
            saved = dict(os.environ)
            os.environ.update(env, PATH=f"{wrapper.parent}{os.pathsep}{env['PATH']}")
            try:
                m = fleet_list.load().machines[0]
                line = services.line(m.serves[0], "127.0.0.57", m.ways[0])
            finally:
                os.environ.clear()
                os.environ.update(saved)
        finally:
            httpd.shutdown()
            httpd.server_close()
        self.assertRegex(line, r"^  web on \d+ \(127\.0\.0\.1 there, through ssh\): \d+ ms median, \d+ ms p90 of 20$")

if __name__ == "__main__":
    unittest.main()
