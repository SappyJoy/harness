#!/usr/bin/env python3
"""milestone-flow hook: point Qwen at the layout contract and report INBOX.md edits.

SessionStart: in a milestone-flow project, point Qwen at the layout contract (the
milestone-flow:layout skill), and to the notes skill where notes/index.md exists, and
remember INBOX.md as Qwen has now seen it.
PostToolUse: if INBOX.md changed since Qwen last saw it, and the tool call wasn't
Qwen reading or editing it, add the new lines to Qwen's context. While a milestone
runner works, only the runner is told; otherwise only the main thread. Other subagents
(reviews) never are.
SubagentStart, SubagentStop: remember which milestone runners are working.

Input: the hook event as JSON on stdin. Output: hook JSON on stdout, or nothing.
State: one copy of INBOX.md per (project, session), and one marker per working
runner, under CLAUDE_PLUGIN_DATA.
"""

import difflib
import hashlib
import json
import os
import sys
import time
from pathlib import Path

INBOX = "INBOX.md"
MAX_LINES = 30
SNAPSHOT_TTL_SECONDS = 14 * 24 * 3600
INBOX_TOOLS = {"Read", "Edit", "Write", "MultiEdit", "read_file", "edit", "write_file"}
RUNNER_AGENT = "runner"  # runs one milestone; gets Inbox news too
RUNNER_TTL_SECONDS = 12 * 3600  # a runner that never reported its stop is forgotten

SESSION_NOTE = """\
This project uses milestone-flow. Human docs: ROADMAP.md, INBOX.md, and REVIEW.md \
while a review waits for the user. Agent docs: .agent/ (milestone files, decisions in force, \
archive). Load the `milestone-flow:layout` skill before you change any of them. The \
user may add notes to INBOX.md at any time; you'll be told when it changes. When the \
user says "go" or "go ahead", use the `milestone-flow:milestone` skill: it answers a \
waiting review first. When they ask what to do or where things stand, use the \
`milestone-flow:guide` skill.
Write what the session finds when it lands, not at the end: a decision of the user's to \
.agent/decisions.md (edited in place), an idea or something to look at later to INBOX.md \
(the inbox skill's rules), work for later to the roadmap or the active milestone's Log. \
While a runner works, INBOX.md only, uncommitted. Before a `/clear` the user says `wrap`."""

NOTES_NOTE = """\
It has project notes too: notes/, small linked notes that show the user how the project \
hangs together. When you change something a note describes, or learn how something \
works, update or write the note; the `milestone-flow:notes` skill has the rules."""

INBOX_NOTE = """\
INBOX.md changed. New or changed lines:
{lines}
Notes starting with `!` are urgent: handle them after your current step. Leave the \
others for the end of the current milestone. If no milestone is in progress, mention \
the new notes briefly in your next reply. Inbox rules: the `milestone-flow:inbox` skill."""


def uses_method(root: Path) -> bool:
    return (root / "ROADMAP.md").is_file() and (root / ".agent" / "milestones").is_dir()


def project_root(folder: Path) -> Path:
    """A worktree under `<project>/.qwen/worktrees/` (a side track)
    belongs to its project: the user's notes are in the main checkout's INBOX.md, not in
    the worktree's older copy."""
    for parent in folder.parents:
        if parent.name == "worktrees" and parent.parent.name == ".qwen":
            return parent.parent.parent
    return folder


def session_key(root: Path, session_id: str) -> str:
    return hashlib.sha1(f"{root.resolve()}\0{session_id}".encode()).hexdigest()[:16]


def snapshot_path(data_dir: Path, root: Path, session_id: str) -> Path:
    return data_dir / "inbox-snapshots" / f"{session_key(root, session_id)}.md"


def runner_marker(data_dir: Path, root: Path, event: dict) -> Path:
    key = session_key(root, event.get("session_id", ""))
    agent = hashlib.sha1(str(event.get("agent_id", "")).encode()).hexdigest()[:12]
    return data_dir / "runners" / f"{key}-{agent}"


def is_runner(event: dict) -> bool:
    agent_type = str(event.get("agent_type") or "")
    return agent_type == RUNNER_AGENT or agent_type.endswith(":" + RUNNER_AGENT)


def runner_working(event: dict, root: Path, data_dir: Path, now: float) -> bool:
    key = session_key(root, event.get("session_id", ""))
    return any(
        now - marker.stat().st_mtime < RUNNER_TTL_SECONDS
        for marker in (data_dir / "runners").glob(f"{key}-*")
    )


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def prune_snapshots(data_dir: Path, now: float) -> None:
    for old in (data_dir / "inbox-snapshots").glob("*.md"):
        if now - old.stat().st_mtime > SNAPSHOT_TTL_SECONDS:
            old.unlink(missing_ok=True)
    for old in (data_dir / "runners").glob("*"):
        if now - old.stat().st_mtime > RUNNER_TTL_SECONDS:
            old.unlink(missing_ok=True)


def added_lines(old: str, new: str) -> list[str]:
    """Non-blank lines of `new` that are inserted or changed relative to `old`."""
    old_lines, new_lines = old.splitlines(), new.splitlines()
    matcher = difflib.SequenceMatcher(a=old_lines, b=new_lines, autojunk=False)
    added = []
    for tag, _, _, j1, j2 in matcher.get_opcodes():
        if tag in ("insert", "replace"):
            added.extend(line for line in new_lines[j1:j2] if line.strip())
    return added


def qwen_saw_inbox(event: dict, inbox: Path) -> bool:
    """True when the tool call itself read or wrote INBOX.md."""
    tool = event.get("tool_name", "")
    tool_input = event.get("tool_input") or {}
    if tool in INBOX_TOOLS:
        path = tool_input.get("file_path")
        if not path:
            return False
        cwd = Path(event.get("cwd") or ".")
        return (cwd / path).resolve() == inbox.resolve()
    if tool in ("Bash", "run_shell_command"):
        return INBOX in (tool_input.get("command") or "")
    return False


def context(event_name: str, text: str) -> dict:
    return {"hookSpecificOutput": {"hookEventName": event_name, "additionalContext": text}}


def format_inbox_note(lines: list[str]) -> str:
    shown = lines[:MAX_LINES]
    if len(lines) > MAX_LINES:
        shown.append(f"… and {len(lines) - MAX_LINES} more lines; read INBOX.md")
    return INBOX_NOTE.format(lines="\n".join(shown))


def take_inbox_change(event: dict, root: Path, data_dir: Path) -> list[str]:
    """Update the snapshot; return lines Qwen hasn't seen yet."""
    inbox = root / INBOX
    snapshot = snapshot_path(data_dir, root, event.get("session_id", ""))
    current = read_text(inbox)
    if not snapshot.exists():
        write_atomic(snapshot, current)
        return []
    previous = read_text(snapshot)
    if previous == current:
        return []
    write_atomic(snapshot, current)
    if qwen_saw_inbox(event, inbox):
        return []
    return added_lines(previous, current)


def on_session_start(event: dict, root: Path, data_dir: Path) -> dict | None:
    if not uses_method(root):
        return None
    prune_snapshots(data_dir, time.time())
    text = SESSION_NOTE
    if (root / "notes" / "index.md").is_file():
        text += " " + NOTES_NOTE
    lines = take_inbox_change(event, root, data_dir)
    if lines:
        text += "\n\n" + format_inbox_note(lines)
    return context("SessionStart", text)


def gets_inbox_news(event: dict, root: Path, data_dir: Path) -> bool:
    """A runner does; the main thread does while no runner works; reviews never do."""
    if event.get("agent_id"):
        if event.get("agent_type"):
            return is_runner(event)
        # 0.x PostToolUse carries no agent_type: the runner's SubagentStart marker names it
        try:
            return time.time() - runner_marker(data_dir, root, event).stat().st_mtime < RUNNER_TTL_SECONDS
        except OSError:
            return False
    return not runner_working(event, root, data_dir, time.time())


def on_post_tool_use(event: dict, root: Path, data_dir: Path) -> dict | None:
    if not gets_inbox_news(event, root, data_dir):
        return None  # keep the news for whoever acts on it
    if not uses_method(root):
        return None
    lines = take_inbox_change(event, root, data_dir)
    if not lines:
        return None
    return context("PostToolUse", format_inbox_note(lines))


def on_subagent_start(event: dict, root: Path, data_dir: Path) -> None:
    if is_runner(event) and uses_method(root):
        write_atomic(runner_marker(data_dir, root, event), "")


def on_subagent_stop(event: dict, root: Path, data_dir: Path) -> None:
    if is_runner(event):
        runner_marker(data_dir, root, event).unlink(missing_ok=True)


HANDLERS = {
    "SessionStart": on_session_start,
    "PostToolUse": on_post_tool_use,
    "SubagentStart": on_subagent_start,
    "SubagentStop": on_subagent_stop,
}


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except json.JSONDecodeError:
        return 0
    handler = HANDLERS.get(event.get("hook_event_name", ""))
    if handler is None:
        return 0
    root = project_root(Path(os.environ.get("CLAUDE_PROJECT_DIR") or event.get("cwd") or "."))
    data_dir = Path(os.environ.get("CLAUDE_PLUGIN_DATA") or Path.home() / ".cache" / "milestone-flow")
    try:
        output = handler(event, root, data_dir)
    except OSError as err:
        print(f"milestone-flow inbox hook: {err}", file=sys.stderr)
        return 1
    if output:
        json.dump(output, sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
