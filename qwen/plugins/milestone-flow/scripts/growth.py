"""How a project's code grew, from git, for the board's Week.

Input: a project's folder, now, the cache folder.
Output: growth(root, now, cache) -> {"loc", "added", "removed", "grew": [{"part", "delta"}],
"new": [part], "big": [{"path", "lines"}]} or None when the folder has no history.

Code files are those with a source extension, outside notes, `.agent/`, vendored and
generated folders and lock files. Lines are the non-blank ones. A part is a folder two
levels deep (`plugins/milestone-flow`), a shallower folder as it is, or `(root)`. `grew`
compares the parts now with those a week ago on the main branch; `new` are the parts
that had no code then; `big` are the files over BIG_FILE lines, tests left out.
Reads git only; writes one cache file per project, keyed by the branch's head and the day.
"""

import json
import os
import re
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path

BIG_FILE = 300  # lines of code: the coding rules give no number for "small"
WEEK = 7
TOP = 3
EXTENSIONS = (
    "py js mjs ts tsx jsx lua sh bash fish zsh rs go c h cpp hpp cc java kt rb swift cs php "
    "scala vue svelte sql"
).split()
SKIPPED = re.compile(
    r"(^|/)(notes|\.agent|node_modules|vendor|dist|build|target|generated|__pycache__|\.venv|venv|\.claude|\.qwen)/"
    r"|\.min\.(js|css)$|-lock\.|\.lock$|_pb2\.py$"
)
TEST = re.compile(r"(^|/)(tests?|__tests__)/|(^|/)test_[^/]*$|[._]test\.[a-z]+$")


def git(root: Path, *args: str) -> str | None:
    try:
        done = subprocess.run(
            ["git", "-C", str(root), *args], capture_output=True, text=True, timeout=60
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def is_code(path: str) -> bool:
    return path.rsplit(".", 1)[-1] in EXTENSIONS and "." in path and not SKIPPED.search(path)


def part_of(path: str) -> str:
    folders = path.split("/")[:-1]
    return "/".join(folders[:2]) or "(root)"


def main_ref(root: Path) -> str | None:
    for ref in ("main", "master"):
        if git(root, "rev-parse", "--verify", "--quiet", f"refs/heads/{ref}") is not None:
            return ref
    return "HEAD" if git(root, "rev-parse", "--verify", "--quiet", "HEAD") is not None else None


def line_counts(root: Path, ref: str) -> dict[str, int]:
    """Non-blank lines per code file at a commit."""
    out = git(root, "grep", "-I", "-c", "-e", "[^[:space:]]", ref, "--") or ""
    counts = {}
    for line in out.splitlines():
        path, _, count = line.removeprefix(f"{ref}:").rpartition(":")
        if is_code(path) and count.isdigit():
            counts[path] = int(count)
    return counts


def churn(root: Path, ref: str, since: str) -> tuple[int, int]:
    """Lines added and removed in code files by the commits since a date."""
    out = git(root, "log", ref, "--no-merges", f"--since={since}", "--numstat", "--format=") or ""
    added = removed = 0
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit() and is_code(parts[2]):
            added, removed = added + int(parts[0]), removed + int(parts[1])
    return added, removed


def by_part(counts: dict[str, int]) -> dict[str, int]:
    parts: dict[str, int] = {}
    for path, lines in counts.items():
        parts[part_of(path)] = parts.get(part_of(path), 0) + lines
    return parts


def compute(root: Path, ref: str, now: float) -> dict:
    week_ago = datetime.fromtimestamp(now - WEEK * 86400).astimezone().isoformat()
    then_commit = (git(root, "rev-list", "-1", f"--before={week_ago}", ref) or "").strip()
    now_counts = line_counts(root, ref)
    then_parts = by_part(line_counts(root, then_commit)) if then_commit else {}
    parts = by_part(now_counts)
    added, removed = churn(root, ref, week_ago)
    deltas = sorted(
        ({"part": p, "delta": n - then_parts.get(p, 0)} for p, n in parts.items()),
        key=lambda d: -d["delta"],
    )
    return {
        "loc": sum(now_counts.values()),
        "added": added,
        "removed": removed,
        "grew": [d for d in deltas if d["delta"] > 0 and d["part"] in then_parts][:TOP],
        "new": [p for p in sorted(parts, key=lambda p: -parts[p]) if p not in then_parts][:TOP],
        "big": sorted(
            ({"path": f, "lines": n} for f, n in now_counts.items() if n > BIG_FILE and not TEST.search(f)),
            key=lambda b: -b["lines"],
        ),
    }


def growth(root: Path, now: float, cache: Path) -> dict | None:
    ref = main_ref(root)
    head = (git(root, "rev-parse", ref) or "").strip() if ref else ""
    if not head:
        return None
    day = datetime.fromtimestamp(now).strftime("%Y-%m-%d")
    file = cache / "growth" / (re.sub(r"\W", "_", str(root)) + ".json")
    try:
        cached = json.loads(file.read_text())
        if cached.get("key") == [head, day, BIG_FILE]:
            return cached["value"]
    except (OSError, ValueError, KeyError, AttributeError):
        pass
    value = compute(root, ref, now)
    file.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=file.parent, prefix="growth")
    with os.fdopen(fd, "w") as f:
        json.dump({"key": [head, day, BIG_FILE], "value": value}, f)
    os.replace(tmp, file)
    return value
