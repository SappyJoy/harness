#!/usr/bin/env python3
"""Where sessions wait for the user: a hook that records each wait's kind and length.

Runs on Qwen Code's hook events (hooks.json, `async`, so a session never waits for it):

  PermissionRequest                      opens a `permission` wait
  PreToolUse on ask_user_question        opens a `question` wait
  PostToolUse, PostToolUseFailure        ends a permission or question wait of the same
                                         agent (the answer came; the tool's own run counts too)
  Stop                                   opens a wait for the next prompt: `refusal` when auto
                                         mode denied a call in the turn, `guard` when Qwen
                                         Code's worktree guard refused one, `review` when the
                                         last message points at REVIEW.md, else `idle`
  UserPromptSubmit                       ends every wait of the session: the user answered
  SessionEnd                             drops the session's open waits (nobody answered)

A Stop wait that a tool event or another Stop replaces was not answered by the user (a
background task woke the session): it is dropped, not recorded. A Stop also drops open
waits a week old (a session killed without SessionEnd).

Writes counts and times only, never content, under $XDG_CACHE_HOME/claude-board/waits/:
  open/<session>.<agent>    "START KIND ROOT" of a wait still open
  prompted/<session>        the time of the session's last prompt (a late Stop opens nothing)
  YYYY-MM-DD.tsv            "START\tSECONDS\tKIND\tROOT" per ended wait, by the day it began
ROOT is the project's folder (week.py sums them). Headless runs (entrypoint `sdk-*`) are
left out: their permission requests are denied unasked, and nobody waits. Standard library only; any error is
swallowed: the hook prints nothing and exits 0. A tool event of a session with no open wait,
the common case, returns before json and pathlib are imported (a few milliseconds).
"""

from __future__ import annotations

import os
import sys
import time

ASKING = {"permission", "question"}  # ended by the answer's tool event
GUARD = "must target its own worktree"  # Qwen Code's worktree guard, in a refused call's result
MIN_SECONDS = 1  # a permission handled faster was not a person answering
STALE = 7 * 86400  # an open wait this old belongs to a session that was killed
PART_STALE = 60  # seconds: a half-written file this old was cut short


def project_root(cwd: str) -> str:
    """The milestone-flow project, else the git root, else the folder; a worktree under
    `<project>/.qwen/worktrees/` belongs to its project (as board.find_root says)."""
    from pathlib import Path
    start = Path(cwd)
    for folder in start.parents:
        if folder.name == "worktrees" and folder.parent.name == ".qwen":
            start = folder.parent.parent
            break
    chain = [start, *start.parents]
    for folder in chain:
        if (folder / "ROADMAP.md").is_file() and (folder / ".agent" / "milestones").is_dir():
            return str(folder)
    for folder in chain:
        if (folder / ".git").exists():
            return str(folder)
    return str(start)


def turn_kind(transcript: str) -> str | None:
    """`refusal` or `guard` when the last turn of the transcript had one, else None."""
    import json

    import refusals
    try:
        with open(transcript, "rb") as f:
            f.seek(0, os.SEEK_END)
            start = max(0, f.tell() - refusals.TAIL_BYTES)
            f.seek(start)
            lines = f.read().decode(errors="replace").split("\n")
    except (OSError, TypeError):
        return None
    kind = None
    for line in lines[1:] if start else lines:
        if '"user"' not in line and '"tool_result"' not in line:
            continue
        try:
            entry = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if not isinstance(entry, dict) or entry.get("type") not in ("user", "tool_result"):
            continue
        if refusals.is_prompt(entry):
            kind = None
        elif str(entry.get("toolDenialKind") or "").startswith("automode") or refusals.classify(entry):
            kind = "refusal"
        elif kind is None and GUARD in line and any(
                b.get("is_error") and GUARD in refusals.result_text(b)[:400] for b in refusals.tool_results(entry)):
            kind = "guard"  # the guard's own error, not a file read that quotes it
    return kind


def stop_kind(event: dict) -> str:
    kind = turn_kind(event.get("transcript_path") or "")
    if kind:
        return kind
    return "review" if "REVIEW.md" in str(event.get("last_assistant_message") or "") else "idle"


def opened(event: dict) -> str | None:
    """The kind of wait this event opens, if any."""
    name = event.get("hook_event_name")
    if name == "PermissionRequest":  # ask_user_question's own request stays a question
        return "question" if event.get("tool_name") in ("AskUserQuestion", "ask_user_question") else "permission"
    if name == "PreToolUse":
        return "question" if event.get("tool_name") in ("AskUserQuestion", "ask_user_question") else None
    if name == "Notification":
        # 0.x notifies permission_prompt / idle_prompt / auth_success: the first two are
        # already waits of the PermissionRequest and Stop hooks; no question type exists.
        return None
    if name == "Stop":
        return stop_kind(event)
    return None


def read_open(path: Path) -> tuple[float, str, str] | None:
    try:
        start, kind, root = path.read_text().split(" ", 2)
        return float(start), kind, root
    except (OSError, ValueError):
        return None


def record(cache: Path, start: float, kind: str, root: str, now: float) -> None:
    seconds = now - start
    if seconds < 0 or (kind in ASKING and seconds < MIN_SECONDS):
        return
    day = time.strftime("%Y-%m-%d", time.localtime(start))
    with open(cache / f"{day}.tsv", "a") as f:
        f.write(f"{start:.0f}\t{seconds:.0f}\t{kind}\t{root}\n")


def prune(folders: list[Path], now: float) -> None:
    """Drop open waits and prompt marks of sessions that died without SessionEnd (killed),
    after STALE seconds, by the file's age: a file another hook is writing is young."""
    for folder in folders:
        for path in folder.glob("*") if folder.is_dir() else []:  # glob skips .part files
            try:
                if now - path.stat().st_mtime > STALE:
                    path.unlink(missing_ok=True)
            except OSError:
                pass
        for path in folder.glob(".*") if folder.is_dir() else []:  # a write cut short
            try:
                if now - path.stat().st_mtime > PART_STALE:
                    path.unlink(missing_ok=True)
            except OSError:
                pass


def write(path: Path, text: str) -> None:
    """Whole or not at all: a reader never sees half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(f".{path.name}.{os.getpid()}")
    part.write_text(text)
    os.replace(part, path)


def handle(event: dict, cache: Path, now: float) -> None:
    session = str(event.get("session_id") or "")
    name = event.get("hook_event_name")
    if not session or "/" in session or name is None:
        return
    folder, prompted = cache / "open", cache / "prompted"
    agent = str(event.get("agent_id") or "main").replace("/", "_")
    mine = folder / f"{session}.{agent}"

    if name in ("UserPromptSubmit", "SessionEnd"):
        if name == "UserPromptSubmit":  # a Stop hook still reading its transcript must not open after this
            write(prompted / session, f"{now:.3f}")
        else:
            (prompted / session).unlink(missing_ok=True)
        for path in folder.glob(f"{session}.*") if folder.is_dir() else []:
            wait = read_open(path)
            if wait and wait[0] > now:
                continue  # opened after this prompt (this hook ran late): the next turn's wait
            if wait and name == "UserPromptSubmit":
                record(cache, wait[0], wait[1], wait[2], now)
            path.unlink(missing_ok=True)
        return

    if name == "Stop" and answered_since(prompted / session, now):
        return  # this hook ran late: the user's next turn has begun, leave it alone
    kind = opened(event)
    if kind is None and name not in ("PostToolUse", "PostToolUseFailure"):
        return
    wait = read_open(mine) if mine.exists() else None
    if wait and kind == "question" and wait[1] == "question":
        return  # AskUserQuestion's PreToolUse and PermissionRequest: one question
    if mine.exists() and wait is None:
        mine.unlink(missing_ok=True)  # unreadable: it would keep the fast path off
    if wait:
        if wait[1] in ASKING:
            record(cache, wait[0], wait[1], wait[2], now)
        mine.unlink(missing_ok=True)
    if name == "Stop":
        prune([folder, prompted], now)
    if kind:
        write(mine, f"{now:.3f} {kind} {project_root(str(event.get('cwd') or os.getcwd()))}")


def answered_since(mark: Path, start: float) -> bool:
    """The user's next prompt came while this (async) hook was still working."""
    try:
        return float(mark.read_text()) > start
    except (OSError, ValueError):
        return False


def quick_field(raw: str, key: str) -> str:
    """A top-level string field, found without the json module (empty when not found)."""
    at = raw.find(f'"{key}"')
    if at < 0:
        return ""
    first = raw.find('"', raw.find(":", at) + 1)
    last = raw.find('"', first + 1)
    return raw[first + 1:last] if 0 <= first < last else ""


def nothing_open(raw: str, folder: str) -> bool:
    """A tool event whose session has no open wait: nothing to do."""
    if not quick_field(raw, "hook_event_name").startswith("PostToolUse"):
        return False
    session = quick_field(raw, "session_id")
    try:
        return bool(session) and not any(name.startswith(session + ".") for name in os.listdir(folder))
    except OSError:
        return True  # no open waits at all


def main() -> int:
    try:
        now = time.time()  # when the event came, before this hook's own work
        if os.environ.get("QWEN_CODE_ENTRYPOINT", "").startswith("sdk") or os.environ.get("CLAUDE_CODE_ENTRYPOINT", "").startswith("sdk"):
            return 0  # a headless run (an embedded surface, a trial): nobody waits on it
        raw = sys.stdin.read()
        cache = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "claude-board", "waits")
        if nothing_open(raw, os.path.join(cache, "open")):
            return 0
        import json
        from pathlib import Path

        event = json.loads(raw or "{}")
        if isinstance(event, dict):
            handle(event, Path(cache), now)
    except BaseException:  # a session must never notice this hook
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
