#!/usr/bin/env python3
"""The record that a project's full test suites passed, and the check of it.

  suites.py <command> [args...]    run the command; if it exits 0 and the tree has no
                                   uncommitted code, record HEAD as passed

The runner runs its full suites through this in the Check step. runner_stop.py refuses
"done" without the record. The record is one commit id in the checkout's git directory
(per worktree; a linked worktree's record goes to the main checkout's too, where its branch
is merged). Commits after it that change only docs (*.md, .agent/, notes/) keep it
valid, so Finish's roadmap, map and archive commits do not need another run.
Python standard library only.
"""
import subprocess
import sys
from pathlib import Path

RECORD = "milestone-flow-suites"
BLOCKS = "milestone-flow-stop-blocks"


def git(root, *args):
    r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    return r.stdout.rstrip("\n") if r.returncode == 0 else None


def git_dir(root):
    d = git(root, "rev-parse", "--absolute-git-dir")
    return Path(d) if d else None


def is_doc(path):
    return path.endswith(".md") or path.startswith((".agent/", "notes/"))


def code_changes(root, *diff):
    """Paths that are not docs in `git diff --name-only <diff>`; None if git can't say."""
    out = git(root, "diff", "--name-only", *diff)
    return None if out is None else [p for p in out.splitlines() if not is_doc(p)]


def dirty_code(root):
    out = git(root, "status", "--porcelain", "--untracked-files=all")
    paths = [line[3:].split(" -> ")[-1].strip('"') for line in (out or "").splitlines()]
    return [p for p in paths if not is_doc(p)]


def record(root):
    """Record HEAD as passed. False when uncommitted code would make the record a lie."""
    gd = git_dir(root)
    head = git(root, "rev-parse", "HEAD")
    if gd is None or head is None or dirty_code(root):
        return False
    (gd / RECORD).write_text(head + "\n")
    (gd / BLOCKS).unlink(missing_ok=True)
    common = git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if common and Path(common) != gd:  # a linked worktree: its branch is merged in the checkout
        (Path(common) / RECORD).write_text(head + "\n")
    return True


def passed(root):
    """True when the recorded commit and the work tree differ only in docs."""
    gd = git_dir(root)
    if gd is None or not (gd / RECORD).exists():
        return False
    changed = code_changes(root, (gd / RECORD).read_text().strip(), "HEAD")
    return changed == [] and not dirty_code(root)


def main_in(root, argv):
    code = subprocess.run(argv, cwd=root).returncode
    if code:
        return code
    if not record(root):
        print("suites.py: passed, but the tree has uncommitted code: commit it and run again",
              file=sys.stderr)
        return 1
    print("suites.py: recorded HEAD as passed")
    return 0


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    return main_in(Path.cwd(), argv)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
