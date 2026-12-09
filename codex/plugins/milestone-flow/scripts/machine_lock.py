#!/usr/bin/env python3
"""Who holds the GPU and RAM, and who waits: read from the leases `heavy` writes.

  machine_lock.py [--json]

`heavy` (~/.local/bin/heavy) writes one lease file per job in $HEAVY_LOCK_DIR/leases
(default $XDG_RUNTIME_DIR/heavy-lock/leases): key=value lines (pid, start, state
held|waiting, gpu, ram_mb, project, session, since, cmd). A lease whose process is gone
(or whose pid was reused) is dropped here, not deleted: `heavy` clears it. Outsiders are
compute processes on the GPU (nvidia-smi, $HEAVY_NVIDIA_SMI) above $HEAVY_GPU_BUSY_MB
(default 300) that no live lease started. Reads only; Python standard library only.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

BUSY_MB = 300
RESERVE_MB = 6144


def lock_dir() -> Path:
    env = os.environ.get("HEAVY_LOCK_DIR")
    return Path(env) if env else Path(os.environ.get("XDG_RUNTIME_DIR") or "/tmp") / "heavy-lock"


def stat_fields(pid: int) -> list[str]:
    """The fields of /proc/<pid>/stat after the command name (state, ppid, ...); [] if gone."""
    try:
        return Path(f"/proc/{pid}/stat").read_text(encoding="utf-8").rsplit(") ", 1)[1].split()
    except (OSError, IndexError):
        return []


def env_int(name: str, default: int) -> int:
    try:
        return int(os.environ[name])
    except (KeyError, ValueError):
        return default


def parse_lease(path: Path) -> dict | None:
    try:
        fields = dict(line.split("=", 1) for line in path.read_text(encoding="utf-8").splitlines() if "=" in line)
        pid = int(fields["pid"])
        return {
            "pid": pid,
            "start": fields.get("start", ""),
            "state": fields.get("state", "waiting"),
            "gpu": fields.get("gpu") == "1",
            "ram_mb": int(fields.get("ram_mb", 0)),
            "project": fields.get("project", ""),
            "session": fields.get("session", ""),
            "since": int(fields.get("since", 0)),
            "cmd": fields.get("cmd", "").strip(),
            "order": path.name,
        }
    except (OSError, ValueError, KeyError):
        return None


def leases(folder: Path | None = None) -> list[dict]:
    """Live leases, held first, then waiting in the order they will be served."""
    folder = (folder or lock_dir()) / "leases"
    rows = []
    for path in sorted(folder.glob("*")) if folder.is_dir() else []:
        row = None if path.suffix == ".tmp" else parse_lease(path)
        fields = stat_fields(row["pid"]) if row else []
        if row and len(fields) > 19 and fields[19] == row["start"]:
            rows.append(row)
    return sorted(rows, key=lambda r: (r["state"] != "held", r["order"]))


def outsiders(held_pids: set[int], smi_text: str | None = None) -> list[dict]:
    """GPU compute processes above the busy size that descend from none of held_pids."""
    if smi_text is None:
        smi = os.environ.get("HEAVY_NVIDIA_SMI", "nvidia-smi")
        try:
            smi_text = subprocess.run(
                [smi, "--query-compute-apps=pid,used_memory,process_name", "--format=csv,noheader,nounits"],
                capture_output=True,
                text=True,
                timeout=5,
            ).stdout
        except (OSError, subprocess.TimeoutExpired):
            return []
    busy = env_int("HEAVY_GPU_BUSY_MB", BUSY_MB)
    found = []
    for line in smi_text.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 2 or not parts[0].isdigit() or not parts[1].isdigit() or int(parts[1]) < busy:
            continue
        pid, p = int(parts[0]), int(parts[0])
        while p > 1 and p not in held_pids:
            fields = stat_fields(p)
            p = int(fields[1]) if len(fields) > 1 else 0
        if p not in held_pids:
            found.append({
                "pid": pid,
                "mb": int(parts[1]),
                "name": os.path.basename(parts[2]) if len(parts) > 2 else "",
            })
    return found


def collect(folder: Path | None = None) -> dict:
    rows = leases(folder)
    held = [r for r in rows if r["state"] == "held"]
    try:
        total = int(
            next(l for l in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines() if l.startswith("MemTotal:")).split()[1]
        ) // 1024
    except (OSError, StopIteration, ValueError):
        total = 0
    budget = env_int("HEAVY_RAM_BUDGET_MB", max(total - env_int("HEAVY_RAM_RESERVE_MB", RESERVE_MB), 0))
    return {
        "leases": rows,
        "ram": {"held_mb": sum(r["ram_mb"] for r in held), "budget_mb": budget},
        "outsiders": outsiders({r["pid"] for r in rows}),
    }


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    data = collect()
    if "--json" in args:
        print(json.dumps(data))
        return 0
    for r in data["leases"]:
        gpu = " gpu" if r["gpu"] else ""
        print(f"{r['state']:7} {r['project']} {r['session']} {r['ram_mb']} MB{gpu}: {r['cmd']}")
    for o in data["outsiders"]:
        print(f"outside the lock: pid {o['pid']} {o['name']} {o['mb']} MB on the GPU")
    print(f"RAM {data['ram']['held_mb']} of {data['ram']['budget_mb']} MB held")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
