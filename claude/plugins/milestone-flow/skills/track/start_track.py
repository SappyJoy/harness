#!/usr/bin/env python3
"""Start a side track: a background Claude session in its own worktree.

  start_track.py --slug SLUG --idea TEXT [--data PATH ...] [--gpu-free] [--dry-run]

Run it in the project's main checkout. It makes sure the worktree will start from the
checkout's current HEAD (`worktree.baseRef: "head"` in `.claude/settings.local.json`,
merged into the file if there is one), keeps `.claude/worktrees/` out of `git status`
through `.git/info/exclude`, and runs `claude --bg --worktree track-SLUG` with the
track's rules as its prompt, with `permissions.denyInsteadOfPrompting` set for this one
launch (`--settings`): a call that would wait on a prompt is denied and the track goes on.
It also passes `--permission-mode auto`, whatever the project's default mode (in `default`
mode every write is denied, and a track could end without its TRACK.md). It prints the background session's id line. For tests, CLAUDE_BIN names another program in
place of `claude`.
"""

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

DENY_SETTINGS = json.dumps({"permissions": {"denyInsteadOfPrompting": True}})

RULES = """You are a side track of this project, started by the user's main session. Explore \
this one question and report; you are not a milestone and nothing you do merges by itself.

Question: {idea}

Rules:
- You work in this worktree (a branch of its own, started from the main checkout's \
current HEAD). Write code, results and pictures only here.
- The main checkout is {main}. Its files that are not in git ({data}) are readable from \
there: read them in place and never write to them. Do not change any other file of the \
main checkout, and do not switch its branch.
- {gpu}
- Never push, and never create a pull request. Commit in this worktree as you go.
- Never edit ROADMAP.md, INBOX.md, REVIEW.md or any file in .agent/ ; the main session \
keeps those.
- Nobody can answer a permission prompt in this session: a call that needs one is denied. \
Don't retry it or work around it; go on with what doesn't need it, and list each denied \
step in TRACK.md as `(you) <what it was for> — <the command to run or the edit to make>`.
- Keep the user's other sessions in mind: a long job should be small enough to finish in \
about an hour; stop and write down what you have by then.
- Your report is TRACK.md at the root of this worktree, committed: what you tried, with \
numbers and pictures; what worked and what did not; and a proposed milestone in the \
format of the project's layout (id left out; title, a Result in terms the user can see, \
a Plan) or the words "nothing worth it". Start it with a three-line summary. The user \
reads it, not your transcript.
- When TRACK.md is committed, tell the user's phone and desktop, if you have a \
`PushNotification` tool (ToolSearch loads it if it is deferred): one line, \
`{project}: track {slug} is done — TRACK.md`. If a main session is running, tell it in one \
line too. Then stop."""


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower())[:40].strip("-")


def ensure_settings(main: Path) -> bool:
    """Set worktree.baseRef to "head" in the checkout's local settings, keeping the rest.
    True if the file changed."""
    path = main / ".claude" / "settings.local.json"
    try:
        settings = json.loads(path.read_text())
    except FileNotFoundError:
        settings = {}
    worktree = settings.setdefault("worktree", {})
    if not isinstance(worktree, dict):
        raise ValueError(f"{path}: \"worktree\" is not an object")
    if worktree.get("baseRef") == "head":
        return False
    worktree["baseRef"] = "head"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(settings, indent=2) + "\n")
    return True


def hide_worktrees(main: Path) -> None:
    """Keep `.claude/worktrees/` out of `git status` without touching a tracked file."""
    exclude = main / ".git" / "info" / "exclude"
    exclude.parent.mkdir(exist_ok=True)
    have = exclude.read_text() if exclude.exists() else ""
    if ".claude/worktrees/" not in have.splitlines():
        exclude.write_text(have + ("" if have.endswith("\n") or not have else "\n") + ".claude/worktrees/\n")


def prompt(main: Path, slug: str, idea: str, data: list[str], gpu_free: bool) -> str:
    return RULES.format(
        idea=idea,
        slug=slug,
        project=main.name,
        main=main,
        data=", ".join(data) or "none named",
        gpu="You may use the GPU." if gpu_free else "Run nothing on the GPU: another session may hold it. CPU only.",
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--slug")
    ap.add_argument("--idea", required=True)
    ap.add_argument("--data", action="append", default=[])
    ap.add_argument("--gpu-free", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    slug = slugify(args.slug or args.idea)
    if not slug:
        print("give a --slug in letters a-z and digits", file=sys.stderr)
        return 2
    here = Path.cwd()
    if (here / ".claude" / "worktrees" / f"track-{slug}").exists():
        print(f"track-{slug} already exists: take or drop it first, or pick another slug", file=sys.stderr)
        return 2
    if not (here / ".git").is_dir():
        print("run this in the project's main checkout", file=sys.stderr)
        return 2
    text = prompt(here, slug, args.idea, args.data, args.gpu_free)
    if args.dry_run:
        print(text)
        return 0
    try:
        changed = ensure_settings(here)
    except ValueError as err:  # bad JSON is a ValueError too
        print(err, file=sys.stderr)
        return 2
    hide_worktrees(here)
    if changed:
        print('added worktree.baseRef "head" to .claude/settings.local.json')
    cmd = [os.environ.get("CLAUDE_BIN", "claude"), "--bg", "--worktree", f"track-{slug}",
           "--settings", DENY_SETTINGS, "--permission-mode", "auto", "--name", f"track-{slug}", text]
    return subprocess.run(cmd).returncode


if __name__ == "__main__":
    sys.exit(main())
