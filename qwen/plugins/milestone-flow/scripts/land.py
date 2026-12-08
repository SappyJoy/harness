#!/usr/bin/env python3
"""Land the branches background sessions handed off.

  land.py [--list] [--json] [WORKTREE ...]

A background session never merges: it ends with its branch committed in its worktree,
the last commit carrying the trailer `Ready-to-land: M<n>` (a line of its own in any paragraph of
the message counts). Run this in the project's main checkout, never in a worktree.

With no WORKTREE it lands every ready branch; with one it lands that worktree's branch. Landing: rebase the branch on
main in its worktree, fast-forward main (`git merge --ff-only` when the checkout is on
main, else `git fetch . <branch>:main`), remove the worktree, delete the branch. A
conflict aborts the rebase and names the files; nothing else changes. A worktree with
uncommitted changes, or held by a Qwen session that is still alive, is left as it is:
0.x has no CLI to query or stop another session, so a live holder always waits for the
user to close it (the runtime.json sidecars name the live sessions). A background
session can't land (`CLAUDE_JOB_DIR` is set): it hands off.

`--list` prints the ready branches and lands nothing; `--json` prints them as JSON (the
board reads it). Exit 0 when everything asked for landed, 1 when something stopped.
Python standard library only.
"""
import argparse
import json
import os
import re
import socket
import subprocess
import sys
from pathlib import Path

READY = re.compile(r"^Ready-to-land:[ \t]*(\S+)[ \t]*$", re.M)
LOCK_PID = re.compile(r"\(pid (\d+)\b")


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)


def out(cwd, *args) -> str:
    r = git(cwd, *args)
    return r.stdout.strip() if r.returncode == 0 else ""


def is_main_checkout(root: Path) -> bool:
    d, common = out(root, "rev-parse", "--absolute-git-dir"), out(root, "rev-parse", "--git-common-dir")
    return bool(d) and Path(d) == (root / common).resolve() if common else False


def worktrees(root: Path) -> list[dict]:
    """The linked worktrees: path, branch (None when detached), lock reason (None)."""
    found = []
    for block in out(root, "worktree", "list", "--porcelain").split("\n\n")[1:]:
        row = {"path": None, "branch": None, "locked": None}
        for line in block.splitlines():
            key, _, value = line.partition(" ")
            if key == "worktree":
                row["path"] = value
            elif key == "branch":
                row["branch"] = value.removeprefix("refs/heads/")
            elif key == "locked":
                row["locked"] = value or "locked"  # a lock without a reason
        if row["path"]:
            found.append(row)
    return found


def ready_mark(root: Path, branch: str) -> str | None:
    """The milestone of the tip's `Ready-to-land` line, from any paragraph of its message: a
    session may put it in a paragraph of its own before its Co-Authored-By lines."""
    m = READY.search(out(root, "log", "-1", "--format=%B", branch))
    return m[1] if m else None


def ready(root: Path) -> list[dict]:
    """The worktrees whose branch tip is marked ready."""
    rows = []
    for wt in worktrees(root):
        milestone = ready_mark(root, wt["branch"]) if wt["branch"] else None
        if milestone:
            rows.append({**wt, "milestone": milestone, "subject": out(root, "log", "-1", "--format=%s", wt["branch"])})
    return rows


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def agents() -> list[dict]:
    """The live Qwen sessions of this machine, from ~/.qwen's chats' .runtime.json
    sidecars (a pid alive on this host). 0.x has no `agents --json` CLI; a live session
    is always treated as working, as its turn state can't be queried."""
    home = Path(os.environ.get("QWEN_HOME") or Path.home())
    host = socket.gethostname()
    found = []
    for path in sorted((home / ".qwen" / "projects").glob("*/chats/*.runtime.json")):
        try:
            live = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(live, dict) or live.get("hostname") != host:
            continue
        pid = live.get("pid")
        if not isinstance(pid, int) or not alive(pid):
            continue
        sid = str(live.get("session_id") or path.name.removesuffix(".runtime.json"))
        found.append({"sessionId": sid, "id": sid[:8], "pid": pid,
                      "cwd": str(live.get("work_dir") or ""), "kind": "main", "state": "working"})
    return found


def holder(locked: str | None) -> dict | None:
    """The live Qwen session a worktree's lock names ({"state": "working"}: a live
    holder is never landed over); None for no lock or a dead holder."""
    m = LOCK_PID.search(locked or "")
    if not m or not alive(int(m.group(1))):
        return None
    pid = int(m.group(1))
    found = next((a for a in agents() if a.get("pid") == pid), None)
    return {"pid": pid, **(found or {"state": "working"})}


def working_in(path: str) -> dict | None:
    """A live session that runs in `path`: a worktree started by hand has no lock to
    name it."""
    here = Path(path).resolve()
    return next((a for a in agents() if a.get("cwd") and Path(a["cwd"]).resolve() == here), None)


def land(root: Path, wt: dict) -> tuple[bool, str]:
    """Land one worktree's branch; (everything done, what happened)."""
    path, branch = wt["path"], wt["branch"]
    name = f"{wt.get('milestone') or branch} ({branch})"
    session = holder(wt["locked"])
    if session:
        return False, f"{name}: its session ({session.get('id') or session['pid']}) is still alive; close it first, nothing changed"
    if other := working_in(path):
        return False, f"{name}: its session ({other.get('id') or other['pid']}) is still alive in it; close it first, nothing changed"
    dirty = out(path, "status", "--porcelain")
    if dirty:
        files = ", ".join(line[3:] for line in dirty.splitlines()[:5])
        return False, f"{name}: uncommitted changes in {path} ({files}); nothing changed"
    if git(path, "rebase", "-q", "main").returncode:
        files = out(path, "diff", "--name-only", "--diff-filter=U").splitlines()
        git(path, "rebase", "--abort")
        return False, f"{name}: conflict with main in {', '.join(files) or 'unknown files'}; nothing changed"
    if out(root, "branch", "--show-current") == "main":
        moved = git(root, "merge", "-q", "--ff-only", branch)
    else:
        moved = git(root, "fetch", "-q", ".", f"{branch}:main")
    if moved.returncode:
        return False, f"{name}: main did not fast-forward: {moved.stderr.strip()}"
    if wt["locked"]:
        git(root, "worktree", "unlock", path)
    removed = git(root, "worktree", "remove", path)
    if removed.returncode:
        return False, f"{name} landed on main; {path} not removed: {removed.stderr.strip()}"
    if git(root, "branch", "-q", "-d", branch).returncode:  # the checkout is on another branch: -d wants it merged there
        if git(root, "merge-base", "--is-ancestor", branch, "main").returncode or git(root, "branch", "-q", "-D", branch).returncode:
            return False, f"{name} landed on main; branch {branch} not deleted"
    return True, f"{name} landed on main; worktree and branch removed"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("worktree", nargs="*")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    if os.environ.get("CLAUDE_JOB_DIR"):
        print("a background session doesn't land: it hands off, and the checkout lands", file=sys.stderr)
        return 2
    root = Path.cwd()
    top = out(root, "rev-parse", "--show-toplevel")
    if not top or not is_main_checkout(Path(top)):
        print("run land.py in the project's main checkout, not in a worktree", file=sys.stderr)
        return 2
    root = Path(top)
    rows = ready(root)
    if args.json:
        print(json.dumps(rows))
        return 0
    if args.list:
        for r in rows:
            print(f"{r['milestone']} {r['branch']} {r['path']}")
        return 0
    if args.worktree:
        wanted = {str(Path(w).resolve()) for w in args.worktree}
        todo = [w for w in worktrees(root) if w["path"] in wanted and w["branch"]]
        missing = wanted - {w["path"] for w in todo}
        for m in sorted(missing):
            print(f"{m}: not a worktree of this project with a branch")
        marks = {r["path"]: r for r in rows}
        todo = [marks.get(w["path"], w) for w in todo]
    else:
        todo, missing = rows, set()
        if not rows:
            print("nothing to land")
    ok = not missing
    for wt in todo:
        landed, said = land(root, wt)
        print(said)
        ok = ok and landed
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
