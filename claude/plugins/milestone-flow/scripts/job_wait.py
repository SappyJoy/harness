#!/usr/bin/env python3
"""Wait for a long job to end, then print its log's last lines.

  job_wait.py PID LOG [--lines N] [--every SECONDS]

For a runner that reported `Status: waiting on a job` (`Job: <PID> <log>`), run in the
background by the session that started it: its notice brings that session back, with the
lines to pass on when it resumes the runner. Also a runner's own wait on its job. Works on
any process (not only a child): it checks the PID every few seconds; a zombie counts as
ended, and so does a PID that another process took over (its start time changed). Python
standard library only.
"""
import argparse
import os
import time
from collections import deque
from pathlib import Path


def stat_fields(pid: int) -> list[str] | None:
    """The fields of /proc/PID/stat after the command name (state first), None if unreadable."""
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[-1].split()
    except OSError:
        return None


def start_time(pid: int) -> str | None:
    """The process's start, in clock ticks after boot: a reused PID has another one."""
    fields = stat_fields(pid)
    return fields[19] if fields and len(fields) > 19 else None


def alive(pid: int, started: str | None = None) -> bool:
    """Is the process `pid` (the one that started at `started`, if given) still running?"""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # another user's process: /proc says whether it is still ours
        pass
    fields = stat_fields(pid)
    if fields is None:
        return True
    if started is not None and start_time(pid) != started:
        return False
    return fields[0] != "Z"


def last_lines(log: Path, n: int) -> str:
    try:
        with log.open(errors="replace") as f:
            return "".join(deque(f, n))
    except OSError:
        return f"(no log at {log})\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pid", type=int)
    ap.add_argument("log", type=Path)
    ap.add_argument("--lines", type=int, default=20)
    ap.add_argument("--every", type=float, default=15)
    a = ap.parse_args()
    started = start_time(a.pid)
    while alive(a.pid, started):
        time.sleep(a.every)
    print(f"Job {a.pid} ended. The last lines of {a.log}:")
    print(last_lines(a.log, a.lines), end="")


if __name__ == "__main__":
    main()
