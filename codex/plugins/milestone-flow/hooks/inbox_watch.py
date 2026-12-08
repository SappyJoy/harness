#!/usr/bin/env python3
"""Tell a Codex session when the user's INBOX.md changed after a tool call."""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import sys
from pathlib import Path

MAX_LINES = 30


def project(event: dict) -> Path | None:
    cwd = Path(event.get("cwd") or os.getcwd()).resolve()
    for root in (cwd, *cwd.parents):
        if (root / "ROADMAP.md").is_file() and (root / ".agent/milestones").is_dir():
            return root
    return None


def snapshot(data: Path, root: Path, event: dict) -> Path:
    session = event.get("session_id") or event.get("thread_id") or os.getenv("CODEX_SESSION_ID", "")
    key = hashlib.sha256(f"{root}\0{session}".encode()).hexdigest()[:20]
    return data / "inbox-snapshots" / f"{key}.md"


def save(path: Path, contents: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    temp.write_text(contents)
    os.replace(temp, path)


def changes(before: str, after: str) -> list[str]:
    old, new = before.splitlines(), after.splitlines()
    lines = []
    for kind, _, _, start, stop in difflib.SequenceMatcher(
            a=old, b=new, autojunk=False).get_opcodes():
        if kind in ("insert", "replace"):
            lines.extend(line for line in new[start:stop] if line.strip())
    return lines


def touched_inbox(event: dict) -> bool:
    args = event.get("tool_input") or {}
    if isinstance(args, dict):
        return "INBOX.md" in json.dumps(args)
    return False


def context(name: str, note: str) -> dict:
    return {"hookSpecificOutput": {"hookEventName": name, "additionalContext": note}}


def handle(event: dict, data: Path) -> dict | None:
    root = project(event)
    if root is None:
        return None
    inbox = root / "INBOX.md"
    current = inbox.read_text() if inbox.is_file() else ""
    path = snapshot(data, root, event)
    name = event.get("hook_event_name")
    if name == "SessionStart":
        save(path, current)
        note = ("This project uses milestone-flow. Read ROADMAP.md, INBOX.md, "
                ".agent/decisions.md and any REVIEW.md before continuing. "
                "Use the milestone-flow skills and their layout reference for workflow files. "
                "INBOX.md may change while you work; its edits will be delivered after a tool call.")
        return context(name, note)
    if name != "PostToolUse":
        return None
    if not path.is_file():
        save(path, current)
        return None
    previous = path.read_text()
    if previous == current:
        return None
    save(path, current)
    if touched_inbox(event):
        return None
    lines = changes(previous, current)
    if not lines:
        return None
    shown = lines[:MAX_LINES]
    if len(lines) > MAX_LINES:
        shown.append(f"… and {len(lines) - MAX_LINES} more lines; read INBOX.md")
    note = ("INBOX.md changed during this session. New or changed lines:\n" +
            "\n".join(shown) +
            "\nHandle a leading ! after the current step; incorporate other notes at the milestone boundary.")
    return context(name, note)


def main() -> int:
    try:
        event = json.load(sys.stdin)
        data = Path(os.environ["PLUGIN_DATA"])
        result = handle(event, data)
    except (OSError, ValueError, KeyError, TypeError):
        return 0
    if result:
        print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
