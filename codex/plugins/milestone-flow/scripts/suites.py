#!/usr/bin/env python3
"""The record that a project's full test suites passed, and the check of it.

  suites.py <command> [args...]    run the command; if it exits 0 and the tree has no
                                   uncommitted code, record HEAD as passed

Run the full test suites through this in the Check step before Finish. The record is one
commit id in the checkout's git directory (per worktree; a linked worktree's record goes
to the main checkout's too, where its branch is merged). Commits after it that change only
pure docs (*.md excluding SKILL.md and agents/rules docs, .agent/, notes/) keep it valid,
so Finish's roadmap, map, notes, and archive commits do not need another run.
Python standard library only.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

RECORD = "milestone-flow-suites"
BLOCKS = "milestone-flow-stop-blocks"


def git(root: Path, *args: str) -> str | None:
    r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    return r.stdout.rstrip("\n") if r.returncode == 0 else None


def git_dir(root: Path) -> Path | None:
    d = git(root, "rev-parse", "--absolute-git-dir")
    return Path(d) if d else None


def is_doc(path: str) -> bool:
    p = Path(path)
    if p.name == "SKILL.md" or any(part in ("agents", "rules") for part in p.parts[:-1]):
        return False
    return path.endswith(".md") or path.startswith((".agent/", "notes/"))


def code_changes(root: Path, *diff: str) -> list[str] | None:
    """Paths that are not docs in `git diff --name-only <diff>`; None if git can't say."""
    out = git(root, "diff", "--name-only", *diff)
    return None if out is None else [p for p in out.splitlines() if p and not is_doc(p)]


def dirty_code(root: Path) -> list[str]:
    out = git(root, "status", "--porcelain", "--untracked-files=all")
    paths = [line[3:].split(" -> ")[-1].strip('"') for line in (out or "").splitlines() if len(line) >= 4]
    return [p for p in paths if not is_doc(p)]


def record(root: Path) -> bool:
    """Record HEAD as passed. False when uncommitted code would make the record a lie."""
    gd = git_dir(root)
    head = git(root, "rev-parse", "HEAD")
    if gd is None or head is None or dirty_code(root):
        return False
    (gd / RECORD).write_text(head + "\n", encoding="utf-8")
    (gd / BLOCKS).unlink(missing_ok=True)
    common = git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if common and Path(common) != gd:
        (Path(common) / RECORD).write_text(head + "\n", encoding="utf-8")
    return True


def passed_for(root: Path, ref: str = "HEAD") -> bool:
    """True when the recorded commit and `ref` (plus work tree) differ only in docs."""
    gd = git_dir(root)
    if gd is None or not (gd / RECORD).exists():
        return False
    recorded = (gd / RECORD).read_text(encoding="utf-8").strip()
    if not recorded:
        return False
    changed = code_changes(root, recorded, ref)
    return changed == [] and not dirty_code(root)


def passed(root: Path) -> bool:
    """True when the recorded commit and the work tree differ only in docs."""
    return passed_for(root, "HEAD")


def main_in(root: Path, argv: list[str]) -> int:
    code = subprocess.run(argv, cwd=root).returncode
    if code:
        return code
    if not record(root):
        print(
            "suites.py: passed, but the tree has uncommitted code: commit it and run again",
            file=sys.stderr,
        )
        return 1
    print("suites.py: recorded HEAD as passed")
    return 0


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    return main_in(Path.cwd(), argv)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
