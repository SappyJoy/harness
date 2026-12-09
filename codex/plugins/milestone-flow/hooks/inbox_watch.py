#!/usr/bin/env python3
"""Zero-PostToolUse milestone-flow hook: SessionStart guidance + UserPromptSubmit Inbox watch.

- `SessionStart` (orchestrator-only, non-compact sources): injects the milestone-flow
  delegation/layout pointer, optional `notes/` pointer, pending cross-repo skill-queue
  count (inside `codex/toolkit`), and snapshots `INBOX.md` + rollout byte offset
  (pruning stale state files). On `source == "compact"`, exits silently so
  `compaction_guard.py` owns recovery without clobbering pending Inbox snapshots.
- `UserPromptSubmit` (orchestrator-only): runs silent rollout runaway diagnostics via
  `compaction_guard.check_runaway()`, advances the rollout byte-offset cursor on every
  prompt, and diffs `INBOX.md` against the session snapshot while suppressing Codex's
  own `INBOX.md` edits from newly appended rollout JSONL entries (`apply_patch`,
  `item_completed/FileChange` `unified_diff`/`content`, and write-capable
  `CommandExecution`/`exec_command` calls) — zero `PostToolUse` hook overhead.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
import difflib
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time
from typing import Any

HOOKS_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = HOOKS_DIR.parent / "scripts"
for _d in (HOOKS_DIR, SCRIPTS_DIR):
    if str(_d) not in sys.path:
        sys.path.insert(0, str(_d))

import compaction_guard  # noqa: E402
import hook_utils  # noqa: E402

INBOX = "INBOX.md"
MAX_LINES = 30
SNAPSHOT_TTL_SECONDS = 14 * 24 * 3600
BASH_NAMES = {"exec_command", "shell_command", "shell", "Bash"}
READONLY_PARSED_CMD_TYPES = frozenset({"read", "list_files", "search"})
PATCH_FILE_RE = re.compile(r"^\*\*\* (Add File|Update File|Delete File|Move to): (.+)$")
WRITE_CMD_RE = re.compile(
    r"(?:(?:^|[\s;|&(])(?:\d?>>?|&>>?)\s*(?!&)(?!/dev/null(?:\s|$|[;|&)]))|"
    r"\btee\b|\bsed\s+-[^\s]*i|\bperl\s+-[^\s]*i|\bpython3?\b|\bruby\b|\bnode\b|"
    r"\bmv\b|\bcp\b|\brm\b|\btruncate\b|\bpatch\b|"
    r"\bgit\s+(?:checkout|restore|apply|reset|merge|stash|mv|rm)\b)"
)

SESSION_NOTE = """\
This project uses milestone-flow. Human docs: ROADMAP.md, INBOX.md, and REVIEW.md \
while a review waits for the user. Agent docs: .agent/ (milestone files, decisions in force, \
archive). You are the **main orchestrator session**: never edit or write code, tests, \
configs, or other project files inline — even for small milestones, an INBOX pick when \
`Next` is empty, a quick bug fix, or a demo request. Direct edits in the main session are \
ONLY for workflow/map docs (ROADMAP.md, INBOX.md, REVIEW.md, .no-brief, .agent/, briefs/, \
notes/, and AGENTS.md/CLAUDE.md maps). Load `layout` before changing workflow docs, and \
load `milestone` whenever the user asks to work on, build, implement, fix, start, or \
continue a milestone or code task (including "go", "let's go", "go ahead", "go gateless", \
"build M<n>", picking an INBOX item, or replying to a review): handle any review reply \
first and delegate all implementation and rework to `milestone-runner` instead of editing \
inline. Plain status checks ("where are we", "what's next") or read-only explanations can \
be answered directly from ROADMAP.md, REVIEW.md, INBOX.md, and the active milestone. The \
user may add notes to INBOX.md at any time; external changes are delivered on your next \
prompt.
Write what the session finds when it lands, not at the end: a user decision to \
.agent/decisions.md (edited in place), an idea to INBOX.md (the `inbox` skill's rules), \
or work for later to ROADMAP.md / the active milestone Log. While a runner works, write \
only uncommitted INBOX.md notes. Before clearing the session, the user says `wrap`."""

NOTES_NOTE = """\
It has project notes too: notes/, small linked notes showing how the project hangs \
together (editable directly in the main session as workflow docs). When a milestone or \
change affects what a note describes, update it using the `notes` skill."""

INBOX_NOTE = """\
INBOX.md changed. New or changed lines:
{lines}
Notes starting with `!` are urgent: handle them after your current step. Leave the \
others for the end of the current milestone. If no milestone is in progress, mention \
the new notes briefly in your next reply. Inbox rules: the `inbox` skill."""


def session_key(root: Path, sid: str) -> str:
    return hashlib.sha1(f"{root.resolve()}\0{sid}".encode()).hexdigest()[:16]


def snapshot_path(data_dir: Path, root: Path, sid: str) -> Path:
    return data_dir / "inbox-snapshots" / f"{session_key(root, sid)}.md"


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
        if old.suffix not in (".md", ".marker", ".offset"):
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


def _patch_inbox_added_lines(patch_text: str, cwd: Path, inbox: Path) -> tuple[bool, list[str]]:
    """Return `(touches_inbox, non_empty_added_lines_in_inbox)` for an `apply_patch` payload."""
    inbox_resolved = inbox.resolve()
    touches = False
    in_inbox_section = False
    added: list[str] = []
    for raw in patch_text.splitlines():
        m = PATCH_FILE_RE.match(raw)
        if m:
            kind, path_str = m.group(1), m.group(2).strip()
            resolved = (cwd / path_str).resolve()
            if kind == "Move to":
                if resolved == inbox_resolved:
                    touches = True
                    in_inbox_section = True
            else:
                in_inbox_section = resolved == inbox_resolved
                if in_inbox_section:
                    touches = True
            continue
        if raw.startswith("*** End Patch"):
            in_inbox_section = False
            continue
        if in_inbox_section and raw.startswith("+") and not raw.startswith("+++"):
            line = raw[1:]
            if line.strip():
                added.append(line)
    return touches, added


def _file_change_added_lines(change: Mapping[str, Any]) -> list[str] | None:
    """Extract non-empty added lines from a Codex `item_completed/FileChange` change object."""
    ctype = str(change.get("type") or "").lower()
    if ctype == "delete":
        return []
    if ctype == "add":
        content = change.get("content")
        if isinstance(content, str):
            return [line for line in content.splitlines() if line.strip()]
    diff = change.get("unified_diff")
    if isinstance(diff, str):
        lines: list[str] = []
        for raw in diff.splitlines():
            if raw.startswith("+") and not raw.startswith("+++"):
                line = raw[1:]
                if line.strip():
                    lines.append(line)
        return lines
    return None


def _bash_cmd_may_write_inbox(cmd: str) -> bool:
    """True when a shell command may have modified `INBOX.md` (excludes pure reads)."""
    if not cmd:
        return False
    if "inbox_cap.py" in cmd:
        return True
    if INBOX not in cmd:
        return False
    return bool(WRITE_CMD_RE.search(cmd))


def _command_text(raw_command: Any) -> str:
    if isinstance(raw_command, str):
        return raw_command
    if isinstance(raw_command, list):
        if len(raw_command) >= 3 and str(raw_command[-2]) in ("-c", "-lc"):
            return str(raw_command[-1])
        return " ".join(str(part) for part in raw_command)
    return ""


def _complete_rollout_offset(event: Mapping[str, Any]) -> int | None:
    """Return byte offset of the last complete JSONL line (ending in `\\n`), or None if absent."""
    tr_raw = str(event.get("transcript_path") or "").strip()
    if not tr_raw:
        return None
    tr_path = Path(tr_raw)
    try:
        with tr_path.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            if size == 0:
                return 0
            fh.seek(size - 1)
            if fh.read(1) == b"\n":
                return size
            chunk_start = max(0, size - hook_utils.TAIL_BYTES)
            fh.seek(chunk_start)
            tail = fh.read(size - chunk_start)
            last_nl = tail.rfind(b"\n")
            if last_nl != -1:
                return chunk_start + last_nl + 1
            return 0 if chunk_start == 0 else chunk_start
    except OSError:
        return None


def _read_offset(path: Path) -> int:
    raw = read_text(path).strip()
    try:
        return max(0, int(raw))
    except ValueError:
        return 0


def _rollout_inbox_edits_since(
    event: Mapping[str, Any],
    root: Path,
    start_offset: int,
) -> tuple[list[tuple[str, str, list[str] | None]], int | None]:
    """Scan newly appended complete Codex rollout JSONL lines from `start_offset` for `INBOX.md` writes.

    Returns `(edits, new_offset)` where `new_offset` is the exact byte boundary of the last
    complete newline-terminated line processed (never advancing past a partial line at EOF).
    """
    tr_raw = str(event.get("transcript_path") or "").strip()
    if not tr_raw:
        return [], None
    tr_path = Path(tr_raw)
    try:
        with tr_path.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            if size == 0:
                return [], 0
            offset = 0 if size < start_offset else start_offset
            if offset == size:
                return [], size
            read_from = max(offset, size - hook_utils.TAIL_BYTES)
            fh.seek(read_from)
            raw = fh.read()
    except OSError:
        return [], None

    last_nl = raw.rfind(b"\n")
    if last_nl == -1:
        # Incomplete JSONL line at EOF; do not advance cursor past partial bytes.
        return [], offset
    complete = raw[: last_nl + 1]
    new_offset = read_from + last_nl + 1
    text = complete.decode("utf-8", errors="replace")
    lines = text.splitlines()[1:] if read_from > offset else text.splitlines()

    cwd = Path(str(event.get("cwd") or root)).resolve()
    inbox = (root / INBOX).resolve()
    edits: list[tuple[str, str, list[str] | None]] = []
    seen_ids: set[str] = set()
    readonly_cmd_ids: set[str] = set()

    for idx, line in enumerate(lines):
        if not line.strip():
            continue
        if (
            INBOX not in line
            and "inbox_cap.py" not in line
            and "apply_patch" not in line
            and "FileChange" not in line
            and "CommandExecution" not in line
        ):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        typ = obj.get("type")
        payload = obj.get("payload")
        if not isinstance(payload, dict):
            continue
        ptyp = payload.get("type")

        if typ == "response_item" and ptyp == "custom_tool_call" and payload.get("name") == "apply_patch":
            patch = payload.get("input") or ""
            if isinstance(patch, str):
                touches, patch_added = _patch_inbox_added_lines(patch, cwd, inbox)
                if touches:
                    mid = str(payload.get("call_id") or payload.get("id") or f"ap-{idx}")
                    seen_ids.add(mid)
                    edits.append((mid, "apply_patch", patch_added))
        elif typ == "event_msg" and ptyp == "item_completed":
            item = payload.get("item")
            if not isinstance(item, dict):
                continue
            itype = item.get("type")
            if itype == "FileChange":
                changes = item.get("changes")
                if isinstance(changes, dict):
                    mid = str(item.get("id") or f"fc-{idx}")
                    if mid in seen_ids:
                        continue
                    for path_key, change_obj in changes.items():
                        change_map = change_obj if isinstance(change_obj, Mapping) else {}
                        move_path = change_map.get("move_path")
                        matches_path = (cwd / str(path_key)).resolve() == inbox
                        matches_move = isinstance(move_path, str) and (cwd / move_path).resolve() == inbox
                        if matches_path or matches_move:
                            seen_ids.add(mid)
                            edits.append((mid, "file_change", _file_change_added_lines(change_map)))
                            break
            elif itype == "CommandExecution":
                mid = str(item.get("id") or f"ce-{idx}")
                parsed_cmds = item.get("parsed_cmd")
                if (
                    isinstance(parsed_cmds, list)
                    and parsed_cmds
                    and all(
                        isinstance(pc, dict) and str(pc.get("type") or "") in READONLY_PARSED_CMD_TYPES
                        for pc in parsed_cmds
                    )
                ):
                    readonly_cmd_ids.add(mid)
                    continue
                cmd = _command_text(item.get("command"))
                if _bash_cmd_may_write_inbox(cmd):
                    if mid not in seen_ids:
                        seen_ids.add(mid)
                        edits.append((mid, "bash", None))
        elif typ == "response_item" and ptyp == "function_call" and payload.get("name") in BASH_NAMES:
            raw_args = payload.get("arguments") or ""
            cmd = ""
            if isinstance(raw_args, str):
                try:
                    parsed = json.loads(raw_args)
                    if isinstance(parsed, dict):
                        cmd = str(parsed.get("cmd") or parsed.get("command") or "")
                except json.JSONDecodeError:
                    cmd = raw_args
            elif isinstance(raw_args, dict):
                cmd = str(raw_args.get("cmd") or raw_args.get("command") or "")
            if _bash_cmd_may_write_inbox(cmd):
                mid = str(payload.get("call_id") or payload.get("id") or f"sh-{idx}")
                if mid not in seen_ids:
                    seen_ids.add(mid)
                    edits.append((mid, "bash", None))
    if readonly_cmd_ids:
        edits = [e for e in edits if not (e[1] == "bash" and e[0] in readonly_cmd_ids)]
    return edits, new_offset


def _subtract_self_lines(all_added: list[str], self_added: list[str]) -> list[str]:
    remaining_budget = Counter(self_added)
    external: list[str] = []
    for line in all_added:
        if remaining_budget[line] > 0:
            remaining_budget[line] -= 1
        else:
            external.append(line)
    return external


def format_inbox_note(lines: list[str]) -> str:
    shown = lines[:MAX_LINES]
    if len(lines) > MAX_LINES:
        shown.append(f"… and {len(lines) - MAX_LINES} more lines; read INBOX.md")
    return INBOX_NOTE.format(lines="\n".join(shown))


def _save_rollout_offset(offset_file: Path, size: int | None) -> None:
    if size is not None:
        hook_utils.write_atomic(offset_file, str(size))


def take_inbox_change(event: Mapping[str, Any], root: Path, data_dir: Path) -> list[str]:
    inbox = root / INBOX
    sid = hook_utils.session_id(event)
    snapshot = snapshot_path(data_dir, root, sid)
    offset_file = snapshot.with_suffix(".offset")
    current = read_text(inbox)
    if not snapshot.exists():
        hook_utils.write_atomic(snapshot, current)
        _save_rollout_offset(offset_file, _complete_rollout_offset(event))
        return []
    previous = read_text(snapshot)
    if previous == current:
        # Advance cursor to last complete newline so no-op/read commands never suppress future user edits.
        _save_rollout_offset(offset_file, _complete_rollout_offset(event))
        return []

    diff_lines = added_lines(previous, current)
    start_offset = _read_offset(offset_file)
    new_edits, new_offset = _rollout_inbox_edits_since(event, root, start_offset)
    hook_utils.write_atomic(snapshot, current)
    _save_rollout_offset(offset_file, new_offset)

    if new_edits:
        if any(lines is None for _, _, lines in new_edits):
            return []
        self_added: list[str] = []
        for _, _, lines in new_edits:
            if lines:
                self_added.extend(lines)
        return _subtract_self_lines(diff_lines, self_added)
    return diff_lines


def is_toolkit_repo(root: Path) -> bool:
    return (
        (root / ".agents" / "plugins" / "marketplace.json").is_file()
        and (root / "plugins" / "milestone-flow" / ".codex-plugin" / "plugin.json").is_file()
    )


def pending_skill_learnings(root: Path) -> int:
    if not is_toolkit_repo(root):
        return 0
    import skill_queue

    return skill_queue.pending_count()


def on_session_start(event: Mapping[str, Any], root: Path, data_dir: Path) -> dict[str, Any] | None:
    if hook_utils.is_subagent(event):
        return None
    if event.get("source") == "compact":
        return None
    now = time.time()
    prune_snapshots(data_dir, now)
    compaction_guard.prune_state_files(data_dir, now)
    text = SESSION_NOTE
    if (root / "notes" / "index.md").is_file():
        text += " " + NOTES_NOTE
    lines = take_inbox_change(event, root, data_dir)
    if lines:
        text += "\n\n" + format_inbox_note(lines)
    pending = pending_skill_learnings(root)
    if pending:
        text += (
            f"\n\nSkill learning queue has {pending} pending item(s); review with "
            "`python3 plugins/milestone-flow/scripts/skill_queue.py list`."
        )
    return hook_utils.additional_context("SessionStart", text)


def on_user_prompt_submit(event: Mapping[str, Any], root: Path, data_dir: Path) -> dict[str, Any] | None:
    compaction_guard.check_runaway(event, root, data_dir)
    if hook_utils.is_subagent(event):
        return None
    lines = take_inbox_change(event, root, data_dir)
    if not lines:
        return None
    return hook_utils.additional_context("UserPromptSubmit", format_inbox_note(lines))


def handle(event: Mapping[str, Any], data_dir: Path) -> dict[str, Any] | None:
    cwd = Path(str(event.get("cwd") or os.getcwd())).resolve()
    root = hook_utils.find_project_root(cwd)
    if root is None:
        return None
    name = event.get("hook_event_name")
    if name == "SessionStart":
        return on_session_start(event, root, data_dir)
    if name == "UserPromptSubmit":
        return on_user_prompt_submit(event, root, data_dir)
    return None


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return 0
    if not isinstance(event, dict):
        return 0
    data_dir = Path(os.environ.get("PLUGIN_DATA") or Path.home() / ".cache" / "codex-milestone-flow")
    try:
        result = handle(event, data_dir)
    except OSError:
        return 0
    if result:
        print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
