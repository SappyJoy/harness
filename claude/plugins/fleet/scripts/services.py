"""What a machine serves, timed from here: ROUNDS of each service's own request, one after
another, each on a new connection as its clients make them; the median and p90 round trip,
the answer's HTTP status when it isn't 2xx, and the model the reply names (`model_key`). A
service on 127.0.0.1 there only (`local`) is reached through an ssh tunnel over the machine's
way, so its time includes that hop. Standard library only, nothing Linux-only.

line(service, address, way, model="") -> the service's line in `fleet status`
"""
import http.client
import json
import math
import os
import shutil
import socket
import statistics
import subprocess
import time

ROUNDS = 20


def request(service, address: str, port: int, body: bytes):
    """(seconds, HTTP status, reply) of one request on a new connection."""
    method, _, path = service.request.strip().partition(" ")
    path = path.strip() or "/"
    conn = http.client.HTTPConnection(address, port, timeout=10)
    t0 = time.monotonic()
    try:
        conn.request(method, path, body=body or None,
                     headers={"Content-Type": "application/json"} if body else {})
        reply = conn.getresponse()
        data = reply.read()
    finally:
        conn.close()
    return time.monotonic() - t0, reply.status, data


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def tunnel(way, remote: int):
    """(an ssh -L process, its local port), once the port takes connections; None if not."""
    ssh = shutil.which("ssh")
    if not ssh:
        return None
    local = free_port()
    proc = subprocess.Popen([ssh, "-N", "-o", "BatchMode=yes", "-o", "ExitOnForwardFailure=yes",
                             "-L", f"{local}:127.0.0.1:{remote}", way.ssh],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    end = time.monotonic() + 8
    while time.monotonic() < end and proc.poll() is None:
        try:
            socket.create_connection(("127.0.0.1", local), 1).close()
            return proc, local
        except OSError:
            time.sleep(0.1)
    proc.kill()
    proc.wait()
    return None


def ms(secs: float) -> str:
    return f"{secs * 1000:.0f} ms"


def line(service, address: str, way=None, model: str = "") -> str:
    head = f"  {service.name} on {service.port}" + (" (127.0.0.1 there, through ssh)" if service.local else "")
    body = b""
    if service.body:
        path = os.path.expanduser(service.body)
        if os.path.exists(path):
            with open(path, "rb") as f:
                body = f.read()
    opened = None
    host, port = address, service.port
    if service.local:
        opened = tunnel(way, service.port) if way else None
        if not opened:
            return f"{head}: no ssh tunnel to it"
        host, port = "127.0.0.1", opened[1]
    times, statuses, why = [], set(), ""
    try:
        for _ in range(ROUNDS):
            try:
                secs, status, data = request(service, host, port, body)
            except (OSError, http.client.HTTPException) as e:
                why = str(e)[:80] or type(e).__name__
                break
            times.append(secs)
            statuses.add(status)
            if service.model_key and not model:
                try:
                    model = str(json.loads(data).get(service.model_key, ""))[:60]
                except (ValueError, AttributeError):
                    pass
    finally:
        if opened:
            opened[0].kill()
            opened[0].wait()
    if not times:
        return f"{head}: down, {why}"
    parts = [model] if model else []
    parts += [f"answers {s}" for s in sorted(statuses) if not 200 <= s < 300]
    if service.body and not body:
        parts.append(f"not its real request: no {service.body} here")
    p90 = sorted(times)[math.ceil(0.9 * len(times)) - 1]
    parts.append(f"{ms(statistics.median(times))} median, {ms(p90)} p90 of {len(times)}"
                 + (f", then {why}" if why else ""))
    return f"{head}: " + ", ".join(parts)
