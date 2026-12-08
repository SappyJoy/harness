#!/usr/bin/env python3
"""PreToolUse, PostToolUse and PostToolUseFailure hook for Bash, Edit, Write and
MultiEdit: after a call that changed Python or TypeScript files (a Bash command that
exits non-zero, `sed -i … && pytest`, can have changed them too), run the type checkers
on them and on the files that depend on them, and tell Claude about errors the last
commit doesn't have.

Claude in auto mode edits through Bash too (sed, scripts), and the language servers
only report on files the Edit tool touched, so a caller broken by a rename or a changed
signature goes unseen. Both sides are checked in copies of the project built the same
way (trees.py), so only errors the work introduced count, wherever they are.

Input: the hook's JSON on stdin. Output: an additionalContext note, or nothing; a
check that fails stays quiet. Switch: MASON_LSP_AFTER_EDIT. State: $CLAUDE_PLUGIN_DATA
or the temp dir.
"""

from __future__ import annotations

# ruff: noqa: E402
import sys

import switches

if __name__ == "__main__" and not switches.on("AFTER_EDIT"):
    sys.exit()  # off: skip the imports below, about 50 ms on every editing call

import hashlib
import json
import os
import shutil
import subprocess
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import edits
import pycheck
import state
import trees
import tscheck

PLUGIN_ROOT = Path(os.environ.get("CLAUDE_PLUGIN_ROOT") or Path(__file__).resolve().parents[1])
LAUNCHER = PLUGIN_ROOT / "libexec" / "mason"
CHECK_TIMEOUT_S = 60  # hooks.json gives the hook 120
MAX_SHOWN = 10
STALE_AFTER_S = 24 * 3600
LEFTOVER_AFTER_S = 3600  # copies of a check that was killed mid-way
KEEP_HEAD_TREES = 3

Signature = tuple[str, str, str]  # path, rule, message


# --- Comparing results.

def signatures(found: dict[str, list[tuple[int, str, str]]]) -> Counter:
    return Counter((path, rule, message) for path, errors in found.items() for _, rule, message in errors)


def new_errors(before: dict, after: dict, reported: Counter) -> list[tuple[str, int, str, str]]:
    """Errors in `after` beyond those in `before` (counted, so a second copy of an old
    error counts), beyond the copies of each already reported; as (path, line, rule,
    message)."""
    budget = signatures(after) - signatures(before) - reported
    shown = []
    for path in sorted(after):
        for line, rule, message in sorted(after[path]):
            key = (path, rule, message)
            if budget[key] > 0:
                budget[key] -= 1
                shown.append((path, line, rule, message))
    return shown


def still_there(reported: Counter, before: dict, after: dict) -> Counter:
    """The reported errors the work still has. `after` lists every file checked (with
    no errors, too), so in those an error fixed since leaves the count, and bringing it
    back reports it again; elsewhere the count stays."""
    extra = signatures(after) - signatures(before)
    kept = Counter({key: min(n, extra[key]) if key[0] in after else n for key, n in reported.items()})
    return +kept


def note(found: list[tuple[str, int, str, str]]) -> str:
    count = f"{len(found)} new error{'s' if len(found) != 1 else ''}"
    lines = [f"mason-lsp: the type checkers found {count} after this edit, in code the last "
             "commit type-checks without them:"]
    for path, line, rule, message in found[:MAX_SHOWN]:
        first = (message.splitlines() or [""])[0]
        lines.append(f"- {path}:{line}: {first}" + (f" [{rule}]" if rule else ""))
    if len(found) > MAX_SHOWN:
        lines.append(f"- and {len(found) - MAX_SHOWN} more")
    lines.append("Fix them before you finish, unless the task means to leave them.")
    return "\n".join(lines)


# --- Running the checkers on both copies.

class Checker:
    """The checks for one edit: the last commit's results (cached per commit and file
    or project) against the work tree's."""

    def __init__(self, root: Path, folder: Path):
        self.root = root
        self.folder = folder
        self.sha = trees.head_sha(root)
        # per work tree: a copy links to its node_modules, and results depend on its venv
        project = hashlib.sha1(str(root).encode()).hexdigest()[:12]
        self.heads = folder / "head" / project
        self.cache = folder / "results" / project / (self.sha or "none")

    def python(self, changed: list[str], files: list[str], head: Path, live: Path) -> tuple[dict, dict]:
        texts = {}
        for rel in files:
            if pycheck.is_python(rel):
                try:
                    texts[rel] = (live / rel).read_text(errors="replace")
                except OSError:
                    continue
        diffs = pycheck.diffs_against_head(self.root, changed)
        olds = pycheck.head_texts(self.root, changed)
        names: set[str] = set()
        for rel in changed:
            names |= pycheck.changed_names(diffs.get(rel, ""), olds.get(rel), texts.get(rel))
        wanted = pycheck.dependents(texts, changed, names)
        venv = self.root / ".venv" / "bin" / "python"
        python = venv if venv.exists() else None
        cached = state.read_json(self.cache / "python.json", {})
        todo = [f for f in wanted if f not in cached]
        with ThreadPoolExecutor(max_workers=2) as pool:
            before = pool.submit(pycheck.errors, head, todo, LAUNCHER, python, CHECK_TIMEOUT_S)
            after = pool.submit(pycheck.errors, live, wanted, LAUNCHER, python, CHECK_TIMEOUT_S)
            before_found, after_found = before.result(), after.result()
        if before_found is None or after_found is None:
            return {}, {}
        cached.update({f: before_found.get(f, []) for f in todo})
        state.write_json(self.cache / "python.json", cached)
        return {f: cached[f] for f in wanted}, after_found

    def typescript(self, changed: list[str], files: list[str], head: Path, live: Path) -> tuple[dict, dict]:
        wanted = tscheck.projects(files, changed, self.root)
        cached = state.read_json(self.cache / "typescript.json", {})
        todo = [p for p in wanted if p not in cached]
        with ThreadPoolExecutor(max_workers=2) as pool:
            before = pool.submit(tscheck.errors, head, self.root, todo, CHECK_TIMEOUT_S)
            after = pool.submit(tscheck.errors, live, self.root, wanted, CHECK_TIMEOUT_S)
            before_found, after_found = before.result(), after.result()
        cached.update({p: found for p, found in before_found.items() if found is not None})
        state.write_json(self.cache / "typescript.json", cached)
        merged_before: dict = {}
        merged_after: dict = {}
        for p in wanted:  # a project that failed on either side is left out
            if cached.get(p) is None or after_found.get(p) is None:
                continue
            for path in tscheck.files_of(p, files):  # checked, even without errors
                merged_after.setdefault(path, [])
            for path, errors in cached[p].items():
                merged_before.setdefault(path, []).extend(map(tuple, errors))
            for path, errors in after_found[p].items():
                merged_after.setdefault(path, []).extend(errors)
        return _dedupe(merged_before), _dedupe(merged_after)

    def run(self, changed: list[str]) -> tuple[dict, dict]:
        python = [c for c in changed if pycheck.is_python(c)]
        typescript = [c for c in changed if tscheck.is_typescript(c)]
        if not self.sha or not (python or typescript):
            return {}, {}
        head = trees.head_tree(self.root, self.sha, self.heads)
        trees.prune(self.heads, KEEP_HEAD_TREES)
        for used in (self.heads, self.cache.parent):  # _prune drops a work tree's copies unused for a day
            used.mkdir(parents=True, exist_ok=True)
            os.utime(used)
        files = edits.files(self.root)
        live = trees.live_tree(self.root, files, self.folder / "live")
        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                py = pool.submit(self.python, python, files, head, live) if python else None
                ts = pool.submit(self.typescript, typescript, files, head, live) if typescript else None
                before, after = {}, {}
                for job in (py, ts):
                    if job:
                        b, a = job.result()
                        before.update(b)
                        for path, errors in a.items():
                            after.setdefault(path, []).extend(errors)
            return before, after
        finally:
            shutil.rmtree(live, ignore_errors=True)


def _dedupe(found: dict) -> dict:
    """tsc reports a file once per project that includes it."""
    return {path: sorted(set(map(tuple, errors))) for path, errors in found.items()}


# --- The hook.

def _pending(folder: Path, event: dict) -> Path:
    key = event.get("tool_use_id") or f"{event.get('session_id')}-{event.get('tool_name')}"
    return folder / "pending" / f"{state.safe_name(key)}.json"


def _prune(folder: Path, now: float) -> None:
    """Drop what is older than a day: snapshots of calls that never finished, and the
    copies and results of work trees no longer edited (a removed clone, say); and what
    a check killed mid-way left, after an hour."""
    old = [(f, STALE_AFTER_S) for f in (folder / "pending").glob("*.json")]
    old += [(d, STALE_AFTER_S) for kind in ("head", "results") for d in (folder / kind).glob("*")]
    old += [(d, LEFTOVER_AFTER_S) for d in (folder / "live").glob("live-*")]
    old += [(d, LEFTOVER_AFTER_S) for d in (folder / "head").glob("*/.tmp-*")]
    for path, age in old:
        try:
            if now - path.stat().st_mtime > age:
                if path.is_dir():
                    shutil.rmtree(path, ignore_errors=True)
                else:
                    path.unlink()
        except OSError:
            pass


def before_call(event: dict, folder: Path) -> None:
    root = edits.git_root(Path(event.get("cwd") or "."))
    if root:
        state.write_json(_pending(folder, event), {"root": str(root), "snapshot": edits.snapshot(root)})


def after_call(event: dict, folder: Path) -> str | None:
    pending = _pending(folder, event)
    saved = state.read_json(pending, None)
    try:
        pending.unlink()
    except OSError:
        pass
    if not saved:
        return None
    root = Path(saved["root"])
    changed = edits.changed(saved["snapshot"], edits.snapshot(root))
    if not changed:
        return None
    before, after = Checker(root, folder).run(changed)
    reported_file = folder / "reported" / f"{state.safe_name(str(event.get('session_id')))}.json"
    reported = still_there(_read_reported(reported_file), before, after)
    found = new_errors(before, after, reported)
    for path, _, rule, message in found:
        reported[(path, rule, message)] += 1
    state.write_json(reported_file, [[*key, n] for key, n in sorted(reported.items())])
    return note(found) if found else None


def _read_reported(path: Path) -> Counter:
    found: Counter = Counter()
    for item in state.read_json(path, []):
        if isinstance(item, list) and len(item) in (3, 4):
            found[tuple(item[:3])] += item[3] if len(item) == 4 else 1
    return found


def main() -> None:
    if not switches.on("AFTER_EDIT"):
        return
    try:
        event = json.load(sys.stdin)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return
    folder = state.folder("mason-lsp-after-edit")
    name = event.get("hook_event_name")
    try:
        if name == "PreToolUse":
            before_call(event, folder)
            return
        text = after_call(event, folder)
        _prune(folder, time.time())
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, trees.TooBig):
        return  # a check that can't run costs only the check
    if text:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": name or "PostToolUse",
                                                 "additionalContext": text}}))


if __name__ == "__main__":
    main()
