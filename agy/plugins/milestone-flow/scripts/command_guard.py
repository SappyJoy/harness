#!/usr/bin/env python3
"""PreToolUse(run_command) hook: deterministic backpressure for milestone-flow.

Two zero-token deterministic checks:
1. Block `git merge --squash` in milestone-flow repos unless `suites.passed_for()`
   holds for the branch being merged (or the branch diff is strictly pure docs,
   excluding `SKILL.md`, `agents/*.md`, and `rules/*.md`).
2. Block raw shell `sleep` / `pgrep` polling loops (`sleep N`, `while/until ... sleep`,
   `until ! pgrep`), steering workers to `job_wait.py`, reactive wakeup, or `schedule`.

Escape hatches:
- `MILESTONE_FLOW_COMMAND_GUARD=off` (disables both guards)
- `MILESTONE_FLOW_ALLOW_UNVERIFIED_MERGE=1` (bypasses merge guard)
- `MILESTONE_FLOW_ALLOW_SLEEP=1` (bypasses sleep-poll guard)
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import sys
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import hook_utils  # noqa: E402
import suites  # noqa: E402

MODE_ENV = "MILESTONE_FLOW_COMMAND_GUARD"
ALLOW_MERGE_ENV = "MILESTONE_FLOW_ALLOW_UNVERIFIED_MERGE"
ALLOW_SLEEP_ENV = "MILESTONE_FLOW_ALLOW_SLEEP"

SLEEP_LONG_SECONDS = 5.0
FOR_LOOP_SLEEP_SECONDS = 2.0

SHELL_WRAPPERS = {"sh", "bash", "zsh", "dash"}
CONTROL_PREFIXES = {
    "do", "then", "else", "elif", "if", "fi", "{", "}", "!",
    "time", "nohup", "command", "builtin", "exec",
}
POLL_PROBES = {"pgrep", "pidof"}
INSPECT_CMDS = {
    "cat", "tail", "head", "ls", "ps", "pgrep", "pidof", "stat", "wc",
    "grep", "rg", "sed", "awk", "nvidia-smi", "df", "free", "jobs",
}
ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
SLEEP_NUM_RE = re.compile(r"^(\d+(?:\.\d+)?|\.\d+)([smhd])?$", re.IGNORECASE)
HEREDOC_STOP_CHARS = frozenset(" \t\r\n;|&<>()#")
UNIT_MULTIPLIERS = {"": 1.0, "s": 1.0, "m": 60.0, "h": 3600.0, "d": 86400.0}

GIT_GLOBAL_VALUE_FLAGS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env"}
GIT_MERGE_VALUE_FLAGS = {
    "-s", "--strategy", "-X", "--strategy-option", "-m", "-F", "--file",
    "--cleanup", "--into-name",
}

SLEEP_DENY_REASON = (
    "Blocked by milestone-flow command guard: {detail}. Do not poll with raw shell `sleep` "
    "or `pgrep` loops. For long background jobs, launch with output to a log and wait via "
    "`python3 ~/.gemini/config/plugins/milestone-flow/scripts/job_wait.py <PID> <log>` "
    "(with `WaitMsBeforeAsync: 500`); for background tasks or subagents, end your turn and "
    "rely on reactive wakeup; for delayed triggers, use the `schedule` tool."
)

MERGE_DENY_REASON = (
    "Blocked by milestone-flow command guard: refusing `git merge --squash` in `{repo}` "
    "because {detail}. Commit all code changes on the milestone branch and run the project's "
    "full test suite through `python3 ~/.gemini/config/plugins/milestone-flow/scripts/suites.py <cmd>` "
    "before squash-merging."
)


@dataclass(frozen=True)
class CommandSegment:
    exe: str
    args: tuple[str, ...]
    loops: tuple[str, ...]


def _is_truthy(val: str) -> bool:
    return val.strip().lower() in ("1", "true", "yes", "on")


def is_guard_enabled(env: Mapping[str, str] | None = None) -> bool:
    source = os.environ if env is None else env
    return source.get(MODE_ENV, "").strip().lower() not in ("off", "none", "0", "false")


def _read_heredoc_delim(line: str, pos: int) -> tuple[str, int] | None:
    """Read a full shell word heredoc delimiter starting at `pos`, stripping quotes/escapes."""
    n = len(line)
    while pos < n and line[pos] in (" ", "\t"):
        pos += 1
    if pos >= n or line[pos] in HEREDOC_STOP_CHARS:
        return None
    buf: list[str] = []
    while pos < n and line[pos] not in HEREDOC_STOP_CHARS:
        ch = line[pos]
        if ch == "'":
            pos += 1
            while pos < n and line[pos] != "'":
                buf.append(line[pos])
                pos += 1
            if pos < n:
                pos += 1
        elif ch == '"':
            pos += 1
            while pos < n and line[pos] != '"':
                if line[pos] == "\\" and pos + 1 < n:
                    pos += 1
                buf.append(line[pos])
                pos += 1
            if pos < n:
                pos += 1
        elif ch == "\\" and pos + 1 < n:
            buf.append(line[pos + 1])
            pos += 2
        else:
            buf.append(ch)
            pos += 1
    delim = "".join(buf)
    return (delim, pos) if delim else None


def _scan_heredocs_line(
    line: str,
    in_single: bool,
    in_double: bool,
    arith_depth: int,
) -> tuple[list[tuple[str, bool]], bool, bool, int]:
    """Scan one line carrying quote & arithmetic `((...))` state across lines."""
    found: list[tuple[str, bool]] = []
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if in_single:
            if ch == "'":
                in_single = False
            i += 1
            continue
        if in_double:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == '"':
                in_double = False
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch == "'":
            in_single = True
            i += 1
            continue
        if ch == '"':
            in_double = True
            i += 1
            continue
        if ch == "#" and (i == 0 or line[i - 1] in (" ", "\t", ";", "|", "&", "(")):
            break
        if ch == "(" and i + 1 < n and line[i + 1] == "(":
            arith_depth += 1
            i += 2
            continue
        if ch == ")" and i + 1 < n and line[i + 1] == ")" and arith_depth > 0:
            arith_depth -= 1
            i += 2
            continue
        if arith_depth == 0 and ch == "<" and i + 1 < n and line[i + 1] == "<":
            if (i > 0 and line[i - 1] == "<") or (i + 2 < n and line[i + 2] == "<"):
                while i < n and line[i] == "<":
                    i += 1
                continue
            j = i + 2
            strip_tabs = False
            if j < n and line[j] == "-":
                strip_tabs = True
                j += 1
            parsed = _read_heredoc_delim(line, j)
            if parsed is not None:
                delim, end_pos = parsed
                found.append((delim, strip_tabs))
                i = end_pos
                continue
        i += 1
    return found, in_single, in_double, arith_depth


def strip_heredocs(command: str) -> str:
    """Remove heredoc body lines so embedded scripts/strings are not parsed as shell commands."""
    lines = command.splitlines()
    out: list[str] = []
    pending: list[tuple[str, bool]] = []
    in_single = False
    in_double = False
    arith_depth = 0
    for line in lines:
        if pending:
            delim, strip_tabs = pending[0]
            candidate = line.lstrip("\t") if strip_tabs else line
            if candidate == delim:
                pending.pop(0)
            continue
        out.append(line)
        found, in_single, in_double, arith_depth = _scan_heredocs_line(
            line, in_single, in_double, arith_depth
        )
        pending.extend(found)
    return "\n".join(out)


def _tokenize_shell(command: str) -> list[tuple[str, str]]:
    """Quote-aware shell tokenizer yielding ('OP'|'REDIR'|'REDIR_FD'|'WORD', text)."""
    cleaned = strip_heredocs(command)
    tokens: list[tuple[str, str]] = []
    buf: list[str] = []
    in_word = False
    word_quoted = False
    i = 0
    n = len(cleaned)

    def flush() -> None:
        nonlocal in_word, word_quoted
        if in_word:
            tokens.append(("WORD", "".join(buf)))
            buf.clear()
            in_word = False
            word_quoted = False

    while i < n:
        ch = cleaned[i]
        if ch in (" ", "\t", "\r"):
            flush()
            i += 1
        elif ch == "#" and not in_word:
            while i < n and cleaned[i] != "\n":
                i += 1
        elif ch == "\n":
            flush()
            tokens.append(("OP", "\n"))
            i += 1
        elif ch == "&" and i + 1 < n and cleaned[i + 1] == ">":
            flush()
            if i + 2 < n and cleaned[i + 2] == ">":
                tokens.append(("REDIR", "&>>"))
                i += 3
            else:
                tokens.append(("REDIR", "&>"))
                i += 2
        elif ch in (">", "<"):
            # Unquoted digits directly attached to `>`/`<` (e.g. `2>&1`, `2>/dev/null`) are an fd, not an arg.
            if in_word and not word_quoted and "".join(buf).isdigit():
                buf.clear()
                in_word = False
            else:
                flush()
            if ch == "<" and cleaned[i : i + 3] == "<<<":
                tokens.append(("REDIR", "<<<"))
                i += 3
            elif ch == "<" and cleaned[i : i + 2] == "<<":
                i += 3 if cleaned[i : i + 3] == "<<-" else 2
                tokens.append(("REDIR", "<<"))
            elif i + 1 < n and cleaned[i + 1] == "&":
                i += 2
                if i < n and cleaned[i] == "-":
                    i += 1
                    tokens.append(("REDIR_FD", f"{ch}&-"))
                elif i < n and cleaned[i].isdigit():
                    while i < n and cleaned[i].isdigit():
                        i += 1
                    if i < n and cleaned[i] == "-":
                        i += 1
                    tokens.append(("REDIR_FD", f"{ch}&"))
                else:
                    # `>&/tmp/log` or `2>& 1`: target follows as next WORD, so consume it via REDIR.
                    tokens.append(("REDIR", f"{ch}&"))
            elif cleaned[i : i + 2] in (">>", "<>", ">|"):
                tokens.append(("REDIR", cleaned[i : i + 2]))
                i += 2
            else:
                tokens.append(("REDIR", ch))
                i += 1
        elif ch in (";", "|", "&", "(", ")"):
            flush()
            if ch in ("|", "&") and i + 1 < n and cleaned[i + 1] == ch:
                tokens.append(("OP", ch + ch))
                i += 2
            else:
                tokens.append(("OP", ch))
                i += 1
        elif ch == "'":
            in_word = True
            word_quoted = True
            i += 1
            while i < n and cleaned[i] != "'":
                buf.append(cleaned[i])
                i += 1
            if i < n:
                i += 1
        elif ch == '"':
            in_word = True
            word_quoted = True
            i += 1
            while i < n and cleaned[i] != '"':
                if cleaned[i] == "\\" and i + 1 < n and cleaned[i + 1] in ('"', "\\", "$", "`", "\n"):
                    i += 1
                buf.append(cleaned[i])
                i += 1
            if i < n:
                i += 1
        elif ch == "\\" and i + 1 < n:
            if cleaned[i + 1] == "\n":
                i += 2
            else:
                in_word = True
                word_quoted = True
                buf.append(cleaned[i + 1])
                i += 2
        else:
            in_word = True
            buf.append(ch)
            i += 1
    flush()
    return tokens


def _unwrap_command(words: list[str]) -> tuple[str, tuple[str, ...]] | None:
    """Strip env assignments and wrapper prefixes (`env`, `timeout`, `nice`, `heavy`)."""
    idx = 0
    n = len(words)
    while idx < n:
        w = words[idx]
        if w in CONTROL_PREFIXES or ENV_ASSIGN_RE.match(w):
            idx += 1
            continue
        base = Path(w).name
        if base == "env":
            idx += 1
            while idx < n:
                cur = words[idx]
                if cur in ("-u", "--unset") and idx + 1 < n:
                    idx += 2
                elif cur.startswith("-") or ENV_ASSIGN_RE.match(cur):
                    idx += 1
                else:
                    break
            continue
        if base == "timeout":
            idx += 1
            while idx < n and words[idx].startswith("-"):
                if words[idx] in ("-k", "-s") and idx + 1 < n:
                    idx += 2
                else:
                    idx += 1
            if idx < n:
                idx += 1  # duration
            continue
        if base == "nice":
            idx += 1
            if idx < n and words[idx] == "-n" and idx + 1 < n:
                idx += 2
            elif idx < n and words[idx].startswith("-") and words[idx][1:].isdigit():
                idx += 1
            continue
        if base == "heavy":
            idx += 1
            while idx < n and words[idx].startswith("-"):
                if words[idx] in ("-m", "-n") and idx + 1 < n:
                    idx += 2
                else:
                    idx += 1
            continue
        return base, tuple(words[idx + 1 :])
    return None


def _extract_subshell_script(exe: str, args: tuple[str, ...]) -> str | None:
    if exe not in SHELL_WRAPPERS:
        return None
    for idx, arg in enumerate(args):
        if arg == "--":
            break
        if arg == "-c" or (arg.startswith("-") and not arg.startswith("--") and "c" in arg[1:]):
            if idx + 1 < len(args):
                return args[idx + 1]
    return None


def _parse_stream(
    command: str,
    *,
    inherited_loops: tuple[str, ...] = (),
    _depth: int = 0,
) -> list[CommandSegment | str]:
    """Parse shell command into `CommandSegment` entries plus `'('` / `')'` subshell scope markers."""
    tokens = _tokenize_shell(command)
    items: list[list[str] | str] = []
    cur: list[str] = []
    skip_next_word = False

    for kind, val in tokens:
        if kind == "REDIR_FD":
            continue
        if kind == "REDIR":
            skip_next_word = True
            continue
        if kind == "OP":
            skip_next_word = False
            if cur:
                items.append(cur)
                cur = []
            if val in ("(", ")"):
                items.append(val)
            continue
        if skip_next_word:
            skip_next_word = False
            continue
        cur.append(val)
    if cur:
        items.append(cur)

    loop_stack = list(inherited_loops)
    out: list[CommandSegment | str] = []

    for entry in items:
        if isinstance(entry, str):
            out.append(entry)
            continue
        words = entry
        pos = 0
        skip_rest = False
        while pos < len(words):
            w = words[pos]
            if w in ("while", "until"):
                loop_stack.append(w)
                pos += 1
            elif w == "for":
                loop_stack.append("for")
                skip_rest = True
                break
            elif w == "done":
                if loop_stack:
                    loop_stack.pop()
                pos += 1
            elif w in CONTROL_PREFIXES:
                pos += 1
            else:
                break
        if skip_rest or pos >= len(words):
            continue
        unwrapped = _unwrap_command(words[pos:])
        if unwrapped is None:
            continue
        exe, args = unwrapped
        loops_now = tuple(loop_stack)
        out.append(CommandSegment(exe=exe, args=args, loops=loops_now))
        if _depth < 3:
            sub = _extract_subshell_script(exe, args)
            if sub:
                out.append("(")
                out.extend(_parse_stream(sub, inherited_loops=loops_now, _depth=_depth + 1))
                out.append(")")
    return out


def parse_segments(
    command: str,
    *,
    inherited_loops: tuple[str, ...] = (),
    _depth: int = 0,
) -> list[CommandSegment]:
    """Parse a shell command string into executable segments with active loop context."""
    return [
        item
        for item in _parse_stream(command, inherited_loops=inherited_loops, _depth=_depth)
        if isinstance(item, CommandSegment)
    ]


def parse_sleep_seconds(args: tuple[str, ...]) -> float | None:
    """Return total duration in seconds for GNU `sleep` args, or None if infinite/dynamic."""
    durations = [a for a in args if a and not a.startswith("-")]
    if not durations:
        return None
    total = 0.0
    for arg in durations:
        if arg.lower() in ("inf", "infinity"):
            return None
        m = SLEEP_NUM_RE.match(arg)
        if not m:
            return None
        unit = (m.group(2) or "").lower()
        total += float(m.group(1)) * UNIT_MULTIPLIERS[unit]
    return total


def _is_kill_zero(seg: CommandSegment) -> bool:
    return seg.exe == "kill" and any(a in ("-0", "-s0") for a in seg.args)


def _is_passive_inspect(seg: CommandSegment) -> bool:
    if seg.exe in INSPECT_CMDS:
        return True
    if seg.exe == "git" and seg.args and seg.args[0] in ("status", "log", "diff"):
        return True
    return False


def detect_sleep_poll(command: str) -> str | None:
    """Return a short reason if `command` contains a raw shell sleep/pgrep polling loop."""
    segments = parse_segments(command)
    if not segments:
        return None

    for idx, seg in enumerate(segments):
        if "while" in seg.loops or "until" in seg.loops:
            if seg.exe == "sleep":
                return "raw `while`/`until` polling loop with `sleep`"
            if seg.exe in POLL_PROBES or _is_kill_zero(seg):
                return f"raw `while`/`until` process-polling loop with `{seg.exe}`"
        if "for" in seg.loops and seg.exe == "sleep":
            secs = parse_sleep_seconds(seg.args)
            if secs is None or secs >= FOR_LOOP_SLEEP_SECONDS:
                return f"shell `for` polling loop with `sleep {' '.join(seg.args)}`"

    for idx, seg in enumerate(segments):
        if seg.exe != "sleep":
            continue
        secs = parse_sleep_seconds(seg.args)
        if len(segments) == 1:
            return f"standalone `sleep {' '.join(seg.args)}`"
        if secs is None or secs >= SLEEP_LONG_SECONDS:
            return f"long shell `sleep {' '.join(seg.args)}` (>= {int(SLEEP_LONG_SECONDS)}s)"
        # Short sleep followed exclusively by passive log/status inspection is still polling.
        trailing = segments[idx + 1 :]
        if idx == 0 and trailing and all(_is_passive_inspect(s) for s in trailing):
            return f"polling sequence `sleep {' '.join(seg.args)}` before `{trailing[0].exe}`"
    return None


def _parse_git_invocation(args: tuple[str, ...], cur_dir: Path) -> tuple[Path, str, tuple[str, ...]] | None:
    """Extract `(target_dir, subcommand, sub_args)` from a `git` invocation."""
    target_dir = cur_dir
    idx = 0
    n = len(args)
    while idx < n:
        a = args[idx]
        if a == "--":
            idx += 1
            break
        if a in GIT_GLOBAL_VALUE_FLAGS and idx + 1 < n:
            if a == "-C":
                raw = Path(args[idx + 1]).expanduser()
                target_dir = raw.resolve() if raw.is_absolute() else (target_dir / raw).resolve()
            idx += 2
            continue
        if a.startswith("-C") and len(a) > 2:
            raw = Path(a[2:]).expanduser()
            target_dir = raw.resolve() if raw.is_absolute() else (target_dir / raw).resolve()
            idx += 1
            continue
        if a.startswith("-"):
            idx += 1
            continue
        return target_dir, a, args[idx + 1 :]
    return None


def _extract_merge_branch(merge_args: tuple[str, ...]) -> tuple[bool, str | None]:
    has_squash = False
    branch: str | None = None
    idx = 0
    n = len(merge_args)
    while idx < n:
        a = merge_args[idx]
        if a == "--squash":
            has_squash = True
            idx += 1
        elif a == "--":
            if idx + 1 < n and branch is None:
                branch = merge_args[idx + 1]
            break
        elif a in GIT_MERGE_VALUE_FLAGS and idx + 1 < n:
            idx += 2
        elif a.startswith("-"):
            idx += 1
        else:
            if branch is None:
                branch = a
            idx += 1
    return has_squash, branch


def _extract_checkout_target(subcmd: str, args: tuple[str, ...]) -> str | None:
    if subcmd not in ("checkout", "switch"):
        return None
    if any(a in ("-b", "-B", "-c", "-C", "--orphan") for a in args):
        return None
    for a in args:
        if a == "--":
            break
        if a.startswith("-"):
            continue
        return a
    return None


def find_squash_merges(command: str, cwd: Path) -> list[tuple[Path, str | None, str | None]]:
    """Return `(target_dir, branch_ref, checkout_base)` for every `git merge --squash`."""
    cur_dir = cwd.resolve()
    checkout_bases: dict[Path, str] = {}
    scope_stack: list[tuple[Path, dict[Path, str]]] = []
    found: list[tuple[Path, str | None, str | None]] = []

    for item in _parse_stream(command):
        if item == "(":
            scope_stack.append((cur_dir, dict(checkout_bases)))
            continue
        if item == ")":
            if scope_stack:
                cur_dir, checkout_bases = scope_stack.pop()
            continue
        seg = item
        if seg.exe == "cd" and seg.args:
            dest = seg.args[0]
            if dest and dest != "-" and not dest.startswith("$"):
                p = Path(dest).expanduser()
                cur_dir = p.resolve() if p.is_absolute() else (cur_dir / p).resolve()
            continue
        if seg.exe != "git":
            continue
        parsed = _parse_git_invocation(seg.args, cur_dir)
        if parsed is None:
            continue
        target_dir, subcmd, sub_args = parsed
        co_target = _extract_checkout_target(subcmd, sub_args)
        if co_target:
            checkout_bases[target_dir] = co_target
            continue
        if subcmd == "merge":
            has_squash, branch = _extract_merge_branch(sub_args)
            if has_squash:
                found.append((target_dir, branch, checkout_bases.get(target_dir)))
    return found


def is_pure_doc_path(path: str) -> bool:
    """Narrow pure-docs check: delegates to `suites.is_doc` (excludes `SKILL.md`, `agents/*.md`, `rules/*.md`)."""
    return suites.is_doc(path)


def is_pure_docs_merge(root: Path, branch: str | None, base_ref: str | None = None) -> bool:
    """True when `branch` changes only pure docs relative to `base_ref` and tree has no dirty code."""
    if not branch or suites.dirty_code(root):
        return False
    base = base_ref or "HEAD"
    cur_branch = suites.git(root, "rev-parse", "--abbrev-ref", "HEAD")
    if base == "HEAD" and cur_branch == branch:
        # Fallback if checking before checkout to main.
        for candidate in ("main", "master"):
            if suites.git(root, "rev-parse", "--verify", candidate) is not None:
                base = candidate
                break
    out = suites.git(root, "diff", "--name-only", f"{base}...{branch}")
    if out is None:
        return False
    paths = [line.strip() for line in out.splitlines() if line.strip()]
    return all(is_pure_doc_path(p) for p in paths)


def _resolve_git_toplevel(target_dir: Path) -> Path:
    if target_dir.is_dir():
        top = suites.git(target_dir, "rev-parse", "--show-toplevel")
        if top:
            return Path(top).resolve()
    return target_dir.resolve()


def check_squash_merge(
    target_dir: Path,
    branch: str | None,
    checkout_base: str | None,
) -> str | None:
    """Return a denial reason if `git merge --squash` lacks a valid `suites.py` pass."""
    checkout_root = _resolve_git_toplevel(target_dir)
    method_root = hook_utils.project_root(checkout_root)
    if not (hook_utils.uses_method(checkout_root) or hook_utils.uses_method(method_root)):
        return None
    dirty = suites.dirty_code(checkout_root)
    if dirty:
        sample = ", ".join(dirty[:3])
        return MERGE_DENY_REASON.format(
            repo=checkout_root.name,
            detail=f"working tree has uncommitted code ({sample})",
        )
    ok = suites.passed_for(checkout_root, branch) if branch else suites.passed(checkout_root)
    if ok:
        return None
    if is_pure_docs_merge(checkout_root, branch, base_ref=checkout_base):
        return None
    ref_label = branch or "HEAD"
    gd = suites.git_dir(checkout_root)
    if gd is None or not (gd / suites.RECORD).exists():
        detail = f"no `suites.py` pass is recorded for `{ref_label}`"
    else:
        detail = f"`{ref_label}` has code changes since the last recorded `suites.py` pass"
    return MERGE_DENY_REASON.format(repo=checkout_root.name, detail=detail)


def on_pre_tool_use(
    event: Mapping[str, Any],
    root: Path,
    *,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any] | None:
    source_env = os.environ if env is None else env
    if not is_guard_enabled(source_env):
        return None
    tool_call = event.get("toolCall") or {}
    if not isinstance(tool_call, Mapping) or tool_call.get("name") != "run_command":
        return None
    args = tool_call.get("args") or {}
    if not isinstance(args, Mapping):
        return None
    cmd = args.get("CommandLine") or args.get("command") or ""
    if not isinstance(cmd, str) or not cmd.strip():
        return None

    if not _is_truthy(source_env.get(ALLOW_SLEEP_ENV, "")):
        sleep_detail = detect_sleep_poll(cmd)
        if sleep_detail:
            return {"decision": "deny", "reason": SLEEP_DENY_REASON.format(detail=sleep_detail)}

    if not _is_truthy(source_env.get(ALLOW_MERGE_ENV, "")):
        cwd_raw = event.get("cwd")
        cwd = Path(str(cwd_raw)) if cwd_raw else root
        for target_dir, branch, checkout_base in find_squash_merges(cmd, cwd):
            reason = check_squash_merge(target_dir, branch, checkout_base)
            if reason:
                return {"decision": "deny", "reason": reason}

    return None


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return 0
    if not isinstance(event, dict):
        return 0
    if event.get("hookEventName") and event.get("hookEventName") != "PreToolUse":
        return 0
    ws = event.get("workspacePaths") or []
    base = event.get("cwd") or (ws[0] if ws else ".")
    output = on_pre_tool_use(event, hook_utils.project_root(Path(base)))
    if output is not None:
        json.dump(output, sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
