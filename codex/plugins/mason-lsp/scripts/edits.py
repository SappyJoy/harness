"""Which files a tool call changed: a snapshot of the project's changed and untracked
files (size and modification time) before the call, compared with one after it.

Input: a git work tree. Output: paths relative to its root. Outside git, nothing.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

Snapshot = dict[str, list[int]]


def git_root(cwd: Path) -> Path | None:
    try:
        done = subprocess.run(["git", "-C", str(cwd), "rev-parse", "--show-toplevel"],
                              capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return Path(done.stdout.strip()) if done.returncode == 0 and done.stdout.strip() else None


def files(root: Path) -> list[str]:
    """Tracked files and new ones git doesn't ignore."""
    found = []
    for extra in ([], ["--others", "--exclude-standard"]):
        done = subprocess.run(["git", "-C", str(root), "ls-files", "-z", *extra],
                              capture_output=True, text=True, timeout=20)
        found += done.stdout.split("\0") if done.returncode == 0 else []
    return [p for p in dict.fromkeys(found) if p]


def _status_paths(root: Path) -> list[str]:
    done = subprocess.run(["git", "-C", str(root), "status", "--porcelain=v1", "-z",
                           "--untracked-files=all", "--no-renames"],
                          capture_output=True, text=True, timeout=20)
    if done.returncode != 0:
        return []
    return [entry[3:] for entry in done.stdout.split("\0") if len(entry) > 3]


def snapshot(root: Path) -> Snapshot:
    """Changed and untracked files, each with [mtime_ns, size]; [-1, -1] when deleted."""
    found: Snapshot = {}
    for rel in _status_paths(root):
        try:
            st = os.stat(root / rel)
            found[rel] = [st.st_mtime_ns, st.st_size]
        except OSError:
            found[rel] = [-1, -1]
    return found


def changed(before: Snapshot, after: Snapshot) -> list[str]:
    """Files whose state differs: new changes, further changes, and changes undone."""
    return sorted(p for p in set(before) | set(after) if before.get(p) != after.get(p))
