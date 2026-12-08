"""`fleet status`: every machine of the list up or down now, by which way, with GPU memory
free and whose processes, RAM and disk. All ways at once, ssh in batch mode with a short
connect timeout (3 s on a LAN-only machine). Standard library only, nothing Linux-only: a
Linux or macOS machine is read by a POSIX sh probe, a Windows one by nvidia-smi alone, each
with the `loading <model>` line of its services' logs. A machine with a host key is first
found on its LAN (lan.py), and what it serves is timed from here (services.py).

report(fleet, names=()) -> each machine's lines, in the order they answer
"""
import re
import shutil
import socket
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass

import lan
import services

PROBE = r"""
echo @gpu
nvidia-smi --query-gpu=index,pci.bus_id,memory.used,memory.total --format=csv,noheader,nounits 2>/dev/null
echo @apps
nvidia-smi --query-compute-apps=gpu_bus_id,pid,used_memory --format=csv,noheader,nounits 2>/dev/null |
while IFS=', ' read -r bus pid mem; do
  echo "$bus,$(stat -c %U "/proc/$pid" 2>/dev/null || ps -o user= -p "$pid" 2>/dev/null),$mem"
done
echo @mem
grep -E '^(MemTotal|MemAvailable):' /proc/meminfo 2>/dev/null ||
  echo "MemTotal: $(( $(sysctl -n hw.memsize) / 1024 )) kB"
echo @disk
df -Pk "$HOME" | tail -n 1
"""
WINDOWS = "nvidia-smi --query-gpu=index,pci.bus_id,memory.used,memory.total --format=csv,noheader,nounits"
CONNECT = {True: 3, False: 10}  # ConnectTimeout, LAN-only or not
LIMIT = {True: 8, False: 40}  # the whole probe


@dataclass
class Answer:
    up: bool
    text: str  # the probe's output when up, else why not
    secs: float = 0.0


def model_logs(serves, os_name: str) -> str:
    """The probe's tail: each service's `loading <model>` log line, under `@model <name>`."""
    if os_name == "windows":  # inside `cmd /c "…"`: no quotes, so a log path has no spaces
        return "".join(f" & echo @model {s.name} & findstr /b loading {s.log}" for s in serves if s.log)
    return "".join(f"echo '@model {s.name}'\ngrep '^loading ' {s.log} 2>/dev/null | head -n 1\n"
                   for s in serves if s.log)


def models(text: str) -> dict:
    """service name -> the model its log says it loaded."""
    out = {}
    for name, lines in sections(text).items():
        found = next(filter(None, (re.match(r"loading (\S+)", x) for x in lines)), None) \
            if name.startswith("model ") else None
        if found:
            out[name[6:]] = found.group(1)
    return out


def ssh_probe(way, os_name: str, lan_only: bool, serves=()) -> Answer:
    ssh = shutil.which("ssh")
    if not ssh:
        return Answer(False, "no ssh on this machine")
    if not way.login:
        return port_probe(ssh, way.ssh)
    cmd = [ssh, "-T", "-o", "BatchMode=yes", "-o", f"ConnectTimeout={CONNECT[lan_only]}", way.ssh]
    windows = os_name == "windows"
    logs = model_logs(serves, os_name)
    # Windows' ssh shell is cmd or PowerShell (PowerShell or cmd): `cmd /c "…"` runs the same in both
    cmd += [f'cmd /d /c "{WINDOWS}{logs}"'] if windows else ["sh -s"]
    return run(cmd, "" if windows else PROBE + logs, LIMIT[lan_only],
               prefix="@gpu\n" if windows else "")


def local_probe(os_name: str) -> Answer:
    if os_name == "windows" or not shutil.which("sh"):
        return Answer(True, "")
    return run(["sh", "-s"], PROBE, 20)


def run(cmd, stdin: str, limit: float, prefix: str = "") -> Answer:
    t0 = time.monotonic()
    try:
        p = subprocess.run(cmd, input=stdin, capture_output=True, text=True, timeout=limit)
    except subprocess.TimeoutExpired:
        return Answer(False, f"no answer in {limit:g} s")
    secs = time.monotonic() - t0
    if p.returncode == 255:
        why = [line for line in p.stderr.splitlines() if line.strip()]
        return Answer(False, (why[-1] if why else "ssh failed")[:120], secs)
    return Answer(True, prefix + p.stdout, secs)


def port_probe(ssh: str, alias: str) -> Answer:
    """Only whether the way's ssh port answers, for a root-only login."""
    try:
        conf = subprocess.run([ssh, "-G", alias], capture_output=True, text=True, timeout=5).stdout
    except subprocess.TimeoutExpired:
        return Answer(False, "ssh -G hung")
    opts = dict(line.split(" ", 1) for line in conf.splitlines() if " " in line)
    t0 = time.monotonic()
    try:
        with socket.create_connection((opts.get("hostname", alias), int(opts.get("port", 22))), CONNECT[False]) as s:
            banner = s.recv(64)
    except OSError as e:
        return Answer(False, str(e)[:120])
    if not banner.startswith(b"SSH-"):
        return Answer(False, "no ssh server answered")
    return Answer(True, "", time.monotonic() - t0)


def sections(text: str) -> dict:
    out, name = {}, None
    for line in text.splitlines():
        if line.startswith("@"):
            name = line[1:].strip()
            out[name] = []
        elif name and line.strip():
            out[name].append(line.strip())
    return out


def gb(mib: float) -> str:
    return f"{mib / 1024:.1f}"


def details(text: str) -> list:
    """The probe's output as one or two lines: GPUs, then RAM and disk."""
    s = sections(text)
    owners = {}  # bus id -> {user: MiB}
    for line in s.get("apps", []):
        parts = [p.strip() for p in line.split(",")]
        if len(parts) == 3 and parts[2].isdigit():
            users = owners.setdefault(parts[0].lower(), {})
            users[parts[1] or "?"] = users.get(parts[1] or "?", 0) + int(parts[2])
    gpus = []
    for line in s.get("gpu", []):
        parts = [p.strip() for p in line.split(",")]
        if len(parts) != 4 or not (parts[2].isdigit() and parts[3].isdigit()):
            continue
        used, total = int(parts[2]), int(parts[3])
        who = ", ".join(f"{u} {gb(mib)} GB" for u, mib in owners.get(parts[1].lower(), {}).items())
        gpus.append(f"GPU{parts[0]} {gb(total - used)} of {gb(total)} GB free" + (f" ({who})" if who else ""))
    mem = dict(re.findall(r"^(\w+):\s*(\d+)", "\n".join(s.get("mem", [])), re.M))
    rest = []
    if "MemTotal" in mem:
        total = int(mem["MemTotal"]) / 1024
        rest.append(f"RAM {gb(int(mem['MemAvailable']) / 1024)} of {gb(total)} GB free" if "MemAvailable" in mem
                    else f"RAM {gb(total)} GB")
    disk = (s.get("disk") or [""])[-1].split()
    if len(disk) >= 4 and disk[3].isdigit():
        rest.append(f"disk {gb(int(disk[3]) / 1024)} GB free")
    return [line for line in ("; ".join(gpus), "; ".join(rest)) if line]


def files(way) -> str:
    return "files ok" if way.files else "no files"


def machine_lines(m, here: bool, answers: list, address: str = "") -> list:
    if here:
        return [f"{m.name}: here"] + [f"  {d}" for d in details(answers[0].text)]
    if not m.ways and not address:
        return [f"{m.name}: no way in yet"]
    at = f" at {address}" if address else ""
    up = next(((w, a) for w, a in zip(m.ways, answers) if a.up), None)
    if up:
        way, a = up
        lines = [f"{m.name}: up by {way.ssh}{at} ({files(way)}), {a.secs:.1f} s"]
        lines += [f"  {d}" for d in details(a.text)]
    elif address:
        lines = [f"{m.name}: on the LAN{at}, no ssh"]
    else:
        lines = [f"{m.name}: " + ("out of reach, LAN only (not on its network?)" if m.lan_only else "down")]
    hint = f" (no `Host {m.name}` here: add `fleet.py ssh-config` to ~/.ssh/config)"
    lines += [f"  {w.ssh} ({files(w)}): " + ("up" if a.up else "down, " + a.text
                                             + (hint if m.host_key and "resolve hostname" in a.text else ""))
              for w, a in zip(m.ways, answers) if not (up and w is up[0])]
    return lines


def check(m, here: bool) -> list:
    if here:
        return machine_lines(m, True, [local_probe(m.os)])
    address = ""
    if m.host_key:
        address, looked = lan.find(m)
        if not address:
            return [f"{m.name}: out of reach, LAN only ({looked})"]
    with ThreadPoolExecutor(max_workers=max(1, len(m.ways))) as pool:
        answers = list(pool.map(lambda w: ssh_probe(w, m.os, m.lan_only, m.serves), m.ways))
    lines = machine_lines(m, False, answers, address)
    if address:
        up = next((w for w, a in zip(m.ways, answers) if a.up), None)
        said = next((models(a.text) for a in answers if a.up), {})
        lines += [services.line(s, address, up, said.get(s.name, "")) for s in m.serves]
    return lines


def report(fleet, names=()):
    """Each machine's lines as soon as its ways have answered, so a LAN-only machine off its
    LAN shows within a few seconds while a slow way abroad still runs."""
    unknown = set(names) - {m.name for m in fleet.machines}
    if unknown:
        raise ValueError(f"not in the fleet list: {', '.join(sorted(unknown))}")
    me = fleet.here()
    chosen = [m for m in fleet.machines if not names or m.name in names]
    with ThreadPoolExecutor(max_workers=max(1, len(chosen))) as pool:
        for job in as_completed([pool.submit(check, m, m is me) for m in chosen]):
            yield job.result()
