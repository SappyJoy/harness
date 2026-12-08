"""A LAN machine on whatever address today's network gave it, found by its ssh host key.

A machine with a `host_key` in fleet.toml is looked for at the address it last answered on,
then at its `addresses` (where it has been seen), and only then across the /24 of each of
those addresses that this machine is on too (a hotspot's range): never on another network,
so an office LAN is never swept. Each candidate with its ssh port open is asked its host key
(ssh-keyscan); only the machine's own key counts, so a new address isn't a new machine.

`ssh <name>` reaches it through the block ssh_config() prints: ssh runs connect() as its
ProxyCommand and checks the key against known_hosts() (KnownHostsCommand, OpenSSH 8.5+).
Standard library only, nothing Linux-only. FLEET_CACHE (the last addresses' folder) and
FLEET_LAN_PORT (the ssh port, tests) replace the defaults.

find(machine) -> (address or None, where it looked);  connect(machine) -> exit code
"""
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

KNOCK = 0.8  # seconds a candidate's ssh port has to answer
QUAD = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d{1,3}){3})(?![\d.])")


def port() -> int:
    return int(os.environ.get("FLEET_LAN_PORT") or 22)


def cache() -> Path:
    return Path(os.environ.get("FLEET_CACHE") or Path.home() / ".cache" / "fleet") / "lan.json"


def remembered() -> dict:
    try:
        return json.loads(cache().read_text())
    except (OSError, ValueError):
        return {}


def remember(name: str, address: str) -> None:
    seen = remembered()
    if seen.get(name) != address:
        seen[name] = address
        cache().parent.mkdir(parents=True, exist_ok=True)
        cache().write_text(json.dumps(seen))


def local_addresses() -> set:
    """This machine's IPv4 addresses, Windows' too under WSL (ipconfig.exe)."""
    found = set()
    for cmd in (["ip", "-4", "-o", "addr"], ["ifconfig"], ["ipconfig"], ["ipconfig.exe"]):
        if shutil.which(cmd[0]):
            try:
                out = subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout
            except (OSError, subprocess.TimeoutExpired):
                continue
            found.update(QUAD.findall(out))
    return found


def net(address: str) -> str:
    return address.rsplit(".", 1)[0]


def knock(address: str) -> bool:
    try:
        with socket.create_connection((address, port()), KNOCK):
            return True
    except OSError:
        return False


def keys(addresses: list, kind: str) -> dict:
    """address -> "type base64" from ssh-keyscan, for the addresses that answer."""
    keyscan = shutil.which("ssh-keyscan")
    if not keyscan or not addresses:
        return {}
    cmd = [keyscan, "-T", "2", "-p", str(port()), "-t", kind, *addresses]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout
    except subprocess.TimeoutExpired:
        return {}
    found = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 3 and not line.startswith("#"):
            found[re.sub(r"^\[(.*)\]:\d+$", r"\1", parts[0])] = f"{parts[1]} {parts[2]}"
    return found


def matching(m, addresses: list) -> list:
    """Those of the addresses where the machine's own key answers, in their order."""
    with ThreadPoolExecutor(max_workers=min(128, max(1, len(addresses)))) as pool:
        open_ = [a for a, up in zip(addresses, pool.map(knock, addresses)) if up]
    want = " ".join(m.host_key.split()[:2])
    got = keys(open_, m.host_key.split()[0])
    return [a for a in open_ if got.get(a) == want]


def unique(items) -> list:
    return list(dict.fromkeys(items))


def find(m):
    """(the address the machine answers on now, or None; where it looked, in words)."""
    first = unique([a for a in (remembered().get(m.name),) if a] + m.addresses)
    hit = matching(m, first)
    swept = []
    if not hit:
        mine = {net(a) for a in local_addresses()}
        swept = [n for n in unique(net(a) for a in m.addresses) if n in mine]
        hit = matching(m, [f"{n}.{i}" for n in swept for i in range(1, 255) if f"{n}.{i}" not in first])
    looked = "tried " + ", ".join(first) + ("; swept " + ", ".join(f"{n}.0/24" for n in swept) if swept
                                             else "; this machine is on none of their networks")
    if hit:
        remember(m.name, hit[0])
        return hit[0], looked
    return None, looked


def relay(sock) -> None:
    """stdin to the socket and the socket to stdout, until both ends close (ssh's ProxyCommand)."""
    def up():
        while True:
            data = os.read(0, 65536)
            if not data:
                break
            sock.sendall(data)
        try:
            sock.shutdown(socket.SHUT_WR)
        except OSError:
            pass

    threading.Thread(target=up, daemon=True).start()
    while True:
        data = sock.recv(65536)
        if not data:
            return
        os.write(1, data)


def say(text: str) -> None:
    """To stderr, or to the terminal when ssh sent the ProxyCommand's stderr to /dev/null (it
    does with ControlMaster on), so `ssh <name>` off its LAN says why, not only ssh's
    "Connection closed by UNKNOWN port 65535"."""
    out = sys.stderr
    try:
        if os.path.samestat(os.fstat(2), os.stat(os.devnull)):
            out = open("/dev/tty", "w")
    except OSError:
        pass
    print(text, file=out, flush=True)


def connect(m) -> int:
    address, looked = find(m)
    if not address:
        say(f"fleet: {m.name} is not on this network ({looked})")
        return 255
    try:
        sock = socket.create_connection((address, port()), 10)
    except OSError as e:
        say(f"fleet: {m.name} at {address}: {e}")
        return 255
    with sock:
        sock.settimeout(None)  # an idle ssh session must not end after 10 s
        relay(sock)
    return 0


def known_hosts(fleet) -> str:
    return "".join(f"{m.name} {m.host_key}\n" for m in fleet.machines if m.host_key)


def ssh_config(fleet, script: str) -> str:
    """A `Host` block per machine with a host key: `ssh <name>` finds it on its LAN."""
    run = " ".join(shlex.quote(p) for p in (sys.executable, script))
    blocks = []
    for m in fleet.machines:
        if not m.host_key:
            continue
        user = next((w.ssh.rsplit("@", 1)[0] for w in m.ways if "@" in w.ssh and w.alias == m.name), "")
        blocks.append(f"Host {m.name}\n" + (f"\tUser {user}\n" if user else "")
                      + f"\tHostKeyAlias {m.name}\n\tStrictHostKeyChecking yes\n"
                      f"\tKnownHostsCommand {run} known-hosts\n\tProxyCommand {run} connect {m.name}\n")
    return ("# The fleet's LAN machines, by name on any address (fleet.py ssh-config).\n"
            + "\n".join(blocks))
