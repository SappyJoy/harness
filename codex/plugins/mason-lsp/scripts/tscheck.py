"""TypeScript: the project's tsc projects, and tsc's errors on them in a copy of the
project. An edit to one package can break another (an npm workspace importing its
source), so a TypeScript edit checks the projects that hold the changed files first,
then the others, in parallel.
"""

from __future__ import annotations

import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SUFFIXES = (".ts", ".tsx", ".mts", ".cts")
MAX_PROJECTS = 6
MAX_WORKERS = 3
LINE = re.compile(r"^(?P<file>.+?)\((?P<line>\d+),\d+\): error (?P<code>TS\d+): (?P<message>.*)$")
UNPLACED = re.compile(r"^error (?P<code>TS\d+): (?P<message>.*)$")  # a config error, say
# A solution-style tsconfig.json checks nothing itself: `"files": []` plus references.
NO_FILES = re.compile(r'"files"\s*:\s*\[\s*\]')
REFERENCE = re.compile(r'"path"\s*:\s*"([^"]+)"')

# (line, rule, message) per file
Errors = dict[str, list[tuple[int, str, str]]]


def is_typescript(path: str) -> bool:
    """A file whose edit can change what tsc reports, declaration files included."""
    return path.endswith(SUFFIXES)


def projects(tracked: list[str], changed: list[str], root: Path | None = None) -> list[str]:
    """tsc config files to check, at most MAX_PROJECTS: each folder's tsconfig.json (or
    the configs a solution-style one references), those holding a changed file first,
    nearest first, then the rest, outermost first."""
    configs = []
    for path in tracked:
        if os.path.basename(path) != "tsconfig.json" or "node_modules" in path.split("/"):
            continue
        configs += _referenced(root, path) if root else [path]
    configs = list(dict.fromkeys(configs))

    def folder(config: str) -> str:
        return os.path.dirname(config)

    def holds(config: str) -> bool:
        return any(not folder(config) or c.startswith(folder(config) + "/") for c in changed)

    near = sorted((c for c in configs if holds(c)), key=lambda c: (-_depth(folder(c)), c))
    rest = sorted((c for c in configs if not holds(c)), key=lambda c: (_depth(folder(c)), c))
    return (near + rest)[:MAX_PROJECTS]


def _depth(folder: str) -> int:
    return folder.count("/") if folder else -1


def _referenced(root: Path, config: str) -> list[str]:
    try:
        text = (root / config).read_text(errors="replace")
    except OSError:
        return [config]
    if not NO_FILES.search(text):
        return [config]
    found = []
    for ref in REFERENCE.findall(text):
        path = os.path.normpath(os.path.join(os.path.dirname(config), ref))
        if not path.endswith(".json"):
            path = os.path.join(path, "tsconfig.json")
        if (root / path).is_file():
            found.append(path)
    return found or [config]


def compiler(root: Path, project: str) -> Path | None:
    """The tsc the project installed: node_modules/.bin/tsc in its folder or above it."""
    folder = root / project
    while True:
        tsc = folder / "node_modules" / ".bin" / "tsc"
        if tsc.exists():
            return tsc
        if folder == root or folder == folder.parent:
            return None
        folder = folder.parent


def parse(output: str, tree: Path, config: str = "tsconfig.json") -> Errors:
    """tsc's errors per file, with the copy's path taken out of file names and messages
    (two copies must report the same error alike); an error without a place, as a
    broken config gives, counts against the config."""
    found: Errors = {}
    prefixes = sorted({str(tree) + "/", str(tree.resolve()) + "/"}, key=len, reverse=True)

    def strip(text: str) -> str:
        for prefix in prefixes:
            text = text.replace(prefix, "")
        return text

    for raw in output.splitlines():
        m = LINE.match(raw)
        if m:
            found.setdefault(strip(m["file"]), []).append(
                (int(m["line"]), m["code"], strip(m["message"].strip())))
            continue
        m = UNPLACED.match(raw)
        if m:
            found.setdefault(config, []).append((0, m["code"], strip(m["message"].strip())))
    return found


def project_errors(tree: Path, config: str, tsc: Path, timeout: float) -> Errors | None:
    try:
        done = subprocess.run([str(tsc), "--noEmit", "--pretty", "false", "-p", config],
                              cwd=tree, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode not in (0, 1, 2):
        return None
    return parse(done.stdout, tree, config)


def errors(tree: Path, root: Path, wanted: list[str], timeout: float) -> dict[str, Errors | None]:
    """tsc's errors per config file, each run in `tree` with the tsc from `root`;
    None for a project where it couldn't run."""
    jobs = {c: compiler(root, os.path.dirname(c)) for c in wanted}
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futures = {c: pool.submit(project_errors, tree, c, tsc, timeout)
                   for c, tsc in jobs.items() if tsc}
        return {c: futures[c].result() if c in futures else None for c in wanted}


def files_of(config: str, files: list[str]) -> list[str]:
    """The TypeScript files a config covers, roughly: those under its folder."""
    folder = os.path.dirname(config)
    return [f for f in files if is_typescript(f) and "node_modules" not in f.split("/")
            and (not folder or f.startswith(folder + "/"))]
