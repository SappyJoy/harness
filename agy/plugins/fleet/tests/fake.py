"""Test helpers: a synthetic fleet list in a temp dir and fake `ssh` / `ssh-keyscan` on PATH.

The fakes read $FAKE_SSH, a JSON file: {"<host>": {"G": {...}, "out": "...", "err": "...",
"rc": 0, "sleep": 0, "key": "..."}}. `ssh -G <host>` prints the G options (hostname defaults
to the host). Otherwise it waits `sleep` seconds, or ConnectTimeout and fails like ssh when
that is shorter. `ssh-keyscan ... <address> ...` prints each address's `key`, if it has one.
"""
import json
import os
import stat
import sys
import tempfile
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"

FAKE = r"""#!PYTHON
import json, os, sys, time
hosts = json.load(open(os.environ["FAKE_SSH"]))
args = sys.argv[1:]
if args[:1] == ["-G"]:
    h = hosts.get(args[1], {}).get("G", {})
    print(f"hostname {h.get('hostname', args[1])}\nport {h.get('port', 22)}")
    for k in ("proxyjump", "proxycommand"):
        if k in h:
            print(f"{k} {h[k]}")
    sys.exit(0)
connect, host, k = 99, None, 0
while k < len(args):
    if args[k] == "-o":
        key, _, val = args[k + 1].partition("=")
        if key == "ConnectTimeout":
            connect = int(val)
        k += 2
    elif args[k].startswith("-"):
        k += 1
    else:
        host = args[k]
        break
h = hosts.get(host, {"rc": 255, "err": f"ssh: Could not resolve hostname {host}"})
sys.stdin.read()
if h.get("sleep", 0) > connect:
    time.sleep(connect)
    print(f"ssh: connect to host {host} port 22: Connection timed out", file=sys.stderr)
    sys.exit(255)
time.sleep(h.get("sleep", 0))
sys.stdout.write(h.get("out", ""))
sys.stderr.write(h.get("err", ""))
sys.exit(h.get("rc", 0))
"""

KEYSCAN = r"""#!PYTHON
import json, os, sys
hosts = json.load(open(os.environ["FAKE_SSH"]))
args, k = sys.argv[1:], 0
while k < len(args):
    if args[k] in ("-T", "-p", "-t"):
        k += 2
        continue
    key = hosts.get(args[k], {}).get("key")
    if key:
        print(args[k], key)
    k += 1
"""

LIST = """
house_rules = ["one GPU at a time"]

[machines.laptop]
hostnames = ["laptop-host"]
about = "the work laptop"
ram = "8 GB"
owner = "yours"
for = "where the user works"
ways = []

[machines.gpu-box]
hostnames = ["gpu-box-host"]
gpus = "2x GPU 16 GB"
ram = "128 GB"
owner = "shared team server"
for = "GPU jobs"
prefer = "for any GPU job"
ways = [
  { ssh = "gpu-jump", files = false, via = "the jump host" },
  { ssh = "gpu-direct", files = true, via = "direct SSH" },
]

[machines.jump]
for = "commands only"
ways = [{ ssh = "jump", files = false, login = false }]

[machines.lan-node]
hostnames = ["LAN-NODE-PC"]
os = "windows"
for = "inference on the LAN"
serves = [{ name = "model-api", port = 9000 }, { name = "planner-api", port = 9001 }]
rules = ["ask before installing anything"]
lan_only = true
ways = [{ ssh = "user@192.0.2.10", files = true }]

[machines.mac-mini]
lan_only = true
ways = []
"""


class Sandbox:
    """A temp dir with the fleet list, fake ssh, and isolated HOME/XDG env."""

    def __init__(self, hosts=None, fleet=LIST, hostname="laptop-host"):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        home = root / "home"
        home.mkdir()
        (root / "hosts.json").write_text(json.dumps(hosts or {}))
        bin_ = root / "bin"
        bin_.mkdir()
        for name, text in (("ssh", FAKE), ("ssh-keyscan", KEYSCAN)):
            exe = bin_ / name
            exe.write_text(text.replace("PYTHON", sys.executable))
            exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
        self.env = {
            **os.environ,
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(home / ".config"),
            "PATH": f"{bin_}{os.pathsep}{os.environ['PATH']}",
            "FAKE_SSH": str(root / "hosts.json"),
            "FLEET_HOSTNAME": hostname,
            "FLEET_CACHE": str(root / "cache"),
        }
        if fleet is None:
            self.env.pop("FLEET_LIST", None)
        else:
            (root / "fleet.toml").write_text(fleet)
            self.env["FLEET_LIST"] = str(root / "fleet.toml")

    def __enter__(self):
        self.saved = dict(os.environ)
        os.environ.clear()
        os.environ.update(self.env)
        return self

    def __exit__(self, *exc):
        os.environ.clear()
        os.environ.update(self.saved)
        self.tmp.cleanup()
