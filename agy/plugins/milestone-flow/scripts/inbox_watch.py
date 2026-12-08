#!/usr/bin/env python3
"""milestone-flow hook: point the orchestrator at the layout contract, report INBOX.md edits,
and invoke post-compaction invariant re-injection / runaway diagnostics on PreInvocation.

SessionStart: in a milestone-flow project (top-level orchestrator only), inject the
layout/delegation pointer, `notes`/`book` pointers when present, and snapshot INBOX.md.
PreInvocation: in a single Python spawn, run post-compaction invariant re-injection +
runaway worker diagnostics (`compaction_guard`), and for top-level orchestrators diff
INBOX.md (suppressing the agent's own edit/read via the latest `PLANNER_RESPONSE` in
`transcriptPath` with zero `PostToolUse` hook spawns).
"""

from __future__ import annotations

import difflib
import hashlib
import json
import os
from pathlib import Path
import sys
import time

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import compaction_guard  # noqa: E402
from hook_utils import (  # noqa: E402
    TAIL_BYTES,
    decode_tool_arg,
    inject,
    is_subagent,
    project_root,
    uses_method,
    write_atomic,
)

INBOX = "INBOX.md"
MAX_LINES = 30
SNAPSHOT_TTL_SECONDS = 14 * 24 * 3600
INBOX_TOOLS = {"read_file", "edit_file", "write_file"}

SESSION_NOTE = """\
This project uses milestone-flow. Human docs: ROADMAP.md, INBOX.md, and REVIEW.md \
while a review waits for the user. Agent docs: .agent/ (milestone files, decisions in force, \
archive). You are the **main orchestrator session**: never edit or write code, tests, \
configs, or other project files inline — even for an INBOX pick when `Next` is empty, a quick \
bug fix, or a demo request. Direct edits in main chat are ONLY for workflow docs (ROADMAP.md, \
INBOX.md, REVIEW.md, .agent/, briefs/, notes/, book/, and AGENTS.md/GEMINI.md/CLAUDE.md maps). \
Load `layout` before changing workflow docs, and load `milestone` whenever the user asks to work \
on, build, implement, fix, start, or continue a milestone or code task (including "go", "let's go", \
"go ahead", "go gateless", "build M<n>", picking an INBOX item, or replying to a review): \
answer any waiting review first and delegate all code/milestone execution to a native `self` \
subagent via `invoke_subagent(TypeName="self", ...)` instead of editing inline. When they ask \
where things stand, what's next, or to check/switch the routing profile, read ROADMAP.md, \
REVIEW.md, INBOX.md, and the active milestone (or run `model_profile.py set smart|cost` / `status`) \
and answer directly in a few lines. Plain read-only questions (explaining code or the repo) do not \
need `milestone` or delegation. The user may add notes to INBOX.md at any time; you'll be told \
when it changes.
Write what the session finds when it lands, not at the end: a decision of the user's to \
.agent/decisions.md (edited in place), an idea or something to look at later to INBOX.md \
(the `inbox` skill's rules), work for later to the roadmap or the active milestone's Log. \
While a worker runs, INBOX.md only, uncommitted. Before starting a fresh session the user says `wrap`."""

NOTES_NOTE = """\
It has project notes too: notes/, small linked notes that show the user how the project \
hangs together (editable directly in main chat as workflow docs). When you change something \
a note describes, or learn how something works, update or write the note; the `notes` skill \
has the rules."""

BOOK_NOTE = """\
It has a Project Book too: book/ (human-facing plain-Markdown essays in book/posts/ and \
optional book/glossary.md, editable directly in main chat as workflow docs). \
Keep book prose strictly human-facing (zero agent-process detail); the `book` skill has the \
rules and hooks into milestone Finish."""

INBOX_NOTE = """\
INBOX.md changed. New or changed lines:
{lines}
Notes starting with `!` are urgent: handle them after your current step. Leave the \
others for the end of the current milestone. If no milestone is in progress, mention \
the new notes briefly in your next reply. Inbox rules: the `inbox` skill."""


def session_key(root: Path, conversation_id: str) -> str:
    return hashlib.sha1(f"{root.resolve()}\0{conversation_id}".encode()).hexdigest()[:16]


def snapshot_path(data_dir: Path, root: Path, conversation_id: str) -> Path:
    return data_dir / "inbox-snapshots" / f"{session_key(root, conversation_id)}.md"


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""


def prune_snapshots(data_dir: Path, now: float) -> None:
    snap_dir = data_dir / "inbox-snapshots"
    if not snap_dir.is_dir():
        return
    for old in snap_dir.iterdir():
        if old.suffix not in (".md", ".step"):
            continue
        try:
            if now - old.stat().st_mtime > SNAPSHOT_TTL_SECONDS:
                old.unlink(missing_ok=True)
        except OSError:
            pass


def added_lines(old: str, new: str) -> list[str]:
    old_lines, new_lines = old.splitlines(), new.splitlines()
    matcher = difflib.SequenceMatcher(a=old_lines, b=new_lines, autojunk=False)
    added: list[str] = []
    for tag, _, _, j1, j2 in matcher.get_opcodes():
        if tag in ("insert", "replace"):
            added.extend(line for line in new_lines[j1:j2] if line.strip())
    return added


def _tool_call_touched_inbox(tool_call: dict, cwd: Path, inbox: Path) -> bool:
    tool = tool_call.get("name", "")
    args = tool_call.get("args") or {}
    if not isinstance(args, dict):
        return False
    if tool in INBOX_TOOLS:
        raw_path = decode_tool_arg(args.get("Path") or args.get("path"))
        if not isinstance(raw_path, str) or not raw_path.strip():
            return False
        return (cwd / raw_path).resolve() == inbox.resolve()
    if tool == "run_command":
        raw_cmd = decode_tool_arg(args.get("CommandLine") or args.get("command"))
        return isinstance(raw_cmd, str) and INBOX in raw_cmd
    return False


def _latest_inbox_tool_step(event: dict, root: Path) -> int | None:
    """Return `step_index` of the latest `PLANNER_RESPONSE` if it touched `INBOX.md`, else None."""
    tr_raw = str(event.get("transcriptPath") or "").strip()
    if not tr_raw:
        return None
    tr_path = Path(tr_raw)
    try:
        size = tr_path.stat().st_size
    except OSError:
        return None
    if size == 0:
        return None
    try:
        with tr_path.open("rb") as fh:
            if size > TAIL_BYTES:
                fh.seek(size - TAIL_BYTES)
                lines = fh.read().decode("utf-8", errors="replace").splitlines()[1:]
            else:
                lines = fh.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return None

    cwd = Path(str(event.get("cwd") or root))
    inbox = root / INBOX
    for line in reversed(lines):
        if '"PLANNER_RESPONSE"' not in line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict) or obj.get("type") != "PLANNER_RESPONSE":
            continue
        tool_calls = obj.get("tool_calls") or []
        if isinstance(tool_calls, list) and any(
            isinstance(tc, dict) and _tool_call_touched_inbox(tc, cwd, inbox)
            for tc in tool_calls
        ):
            si = obj.get("step_index")
            return si if isinstance(si, int) else -1
        return None
    return None


def format_inbox_note(lines: list[str]) -> str:
    shown = lines[:MAX_LINES]
    if len(lines) > MAX_LINES:
        shown.append(f"… and {len(lines) - MAX_LINES} more lines; read INBOX.md")
    return INBOX_NOTE.format(lines="\n".join(shown))


def take_inbox_change(event: dict, root: Path, data_dir: Path) -> list[str]:
    inbox = root / INBOX
    snapshot = snapshot_path(data_dir, root, event.get("conversationId", ""))
    current = read_text(inbox)
    if not snapshot.exists():
        write_atomic(snapshot, current)
        return []
    previous = read_text(snapshot)
    if previous == current:
        return []
    step_hit = _latest_inbox_tool_step(event, root)
    if step_hit is not None:
        marker = snapshot.with_suffix(".step")
        prev_marker = read_text(marker).strip()
        if prev_marker != str(step_hit):
            write_atomic(marker, str(step_hit))
            write_atomic(snapshot, current)
            return []
    write_atomic(snapshot, current)
    return added_lines(previous, current)


def is_toolkit_repo(root: Path) -> bool:
    return (
        (root / "plugins" / "milestone-flow" / "plugin.json").is_file()
        and (root / "plugins" / "fleet" / "plugin.json").is_file()
    )


def pending_skill_learnings(root: Path) -> int:
    if not is_toolkit_repo(root):
        return 0
    import skill_queue

    return skill_queue.pending_count()


def on_session_start(event: dict, root: Path, data_dir: Path) -> dict | None:
    if not uses_method(root) or is_subagent(event):
        return None
    now = time.time()
    prune_snapshots(data_dir, now)
    compaction_guard.prune_state_files(data_dir, now)
    text = SESSION_NOTE
    if (root / "notes" / "index.md").is_file():
        text += " " + NOTES_NOTE
    if (root / "book").is_dir():
        text += " " + BOOK_NOTE
    lines = take_inbox_change(event, root, data_dir)
    if lines:
        text += "\n\n" + format_inbox_note(lines)
    pending = pending_skill_learnings(root)
    if pending:
        text += (
            f"\n\nSkill learning queue has {pending} pending item(s); review with "
            "`python3 plugins/milestone-flow/scripts/skill_queue.py list`."
        )
    return inject(text)


def on_pre_invocation(event: dict, root: Path, data_dir: Path) -> dict | None:
    if not uses_method(root):
        return None
    parts: list[str] = []
    compact_note = compaction_guard.check_pre_invocation(event, root, data_dir)
    if compact_note:
        parts.append(compact_note)
    if not is_subagent(event):
        lines = take_inbox_change(event, root, data_dir)
        if lines:
            parts.append(format_inbox_note(lines))
    return inject("\n\n".join(parts)) if parts else None


HANDLERS = {
    "SessionStart": on_session_start,
    "PreInvocation": on_pre_invocation,
}


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except json.JSONDecodeError:
        return 0
    if not isinstance(event, dict):
        return 0
    handler = HANDLERS.get(event.get("hookEventName", ""))
    if handler is None:
        return 0
    ws = event.get("workspacePaths") or []
    base = event.get("cwd") or (ws[0] if ws else ".")
    data_dir = Path(os.environ.get("PLUGIN_DATA") or Path.home() / ".cache" / "milestone-flow")
    try:
        output = handler(event, project_root(Path(base)), data_dir)
    except OSError as err:
        print(f"milestone-flow inbox hook: {err}", file=sys.stderr)
        return 1
    if output is not None:
        json.dump(output, sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
