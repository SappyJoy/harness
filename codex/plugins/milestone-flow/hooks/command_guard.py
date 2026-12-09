#!/usr/bin/env python3
"""PreToolUse(Bash) hook: deterministic backpressure for Codex milestone-flow.

Two zero-token deterministic checks:
1. Block `git merge --squash` in milestone-flow repos unless `suites.passed_for()`
   holds for the branch being merged (or the branch diff is strictly pure docs,
   excluding `SKILL.md`, `agents/*`, and `rules/*`).
2. Block raw shell `sleep` / `pgrep` polling loops (`sleep N`, `while/until ... sleep`,
   `until ! pgrep`, `for ... sleep >= 2s`), steering workers to `scripts/job_wait.py`
   or Codex's persistent shell / reactive wait.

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

HOOKS_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = HOOKS_DIR.parent / "scripts"
for _d in (HOOKS_DIR, SCRIPTS_DIR):
    if str(_d) not in sys.path:
        sys.path.insert(0, str(_d))

import hook_utils  # noqa: E402
import suites  # noqa: E402

MODE_ENV = "MILESTONE_FLOW_COMMAND_GUARD"
ALLOW_MERGE_ENV = "MILESTONE_FLOW_ALLOW_UNVERIFIED_MERGE"
ALLOW_SLEEP_ENV = "MILESTONE_FLOW_ALLOW_SLEEP"

BASH_TOOLS = {"Bash", "exec_command", "shell_command", "shell"}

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
HEREDOC_STOP_CHARS = frozenset(" \t\r\n;|&<>()")
UNIT_MULTIPLIERS = {"": 1.0, "s": 1.0, "m": 60.0, "h": 3600.0, "d": 86400.0}

GIT_GLOBAL_VALUE_FLAGS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env"}
GIT_MERGE_VALUE_FLAGS = {
    "-s", "--strategy", "-X", "--strategy-option", "-m", "-F", "--file",
    "--cleanup", "--into-name",
}

JOB_WAIT_PATH = SCRIPTS_DIR / "job_wait.py"
SUITES_PATH = SCRIPTS_DIR / "suites.py"

SLEEP_DENY_REASON = (
    "Blocked by milestone-flow command guard: {detail}. Do not poll with raw shell `sleep` "
    "or `pgrep` loops. For long background jobs, launch with output to a log and wait via "
    "`python3 {job_wait} <PID> <log>` in a persistent shell or rely on completion notifications."
)

MERGE_DENY_REASON = (
    "Blocked by milestone-flow command guard: refusing `git merge --squash` in `{repo}` "
    "because {detail}. Commit all code changes on the milestone branch and run the project's "
    "full test suite through `python3 {suites_py} <cmd>` before squash-merging."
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
    if pos >= n or line[pos] in HEREDOC_STOP_CHARS or line[pos] == "#":
        return None
    buf: list[str] = []
    saw_quote = False
    while pos < n and line[pos] not in HEREDOC_STOP_CHARS:
        ch = line[pos]
        if ch == "'":
            saw_quote = True
            pos += 1
            while pos < n and line[pos] != "'":
                buf.append(line[pos])
                pos += 1
            if pos < n:
                pos += 1
        elif ch == '"':
            saw_quote = True
            pos += 1
            while pos < n and line[pos] != '"':
                if line[pos] == "\\" and pos + 1 < n and line[pos + 1] in ('"', "\\", "$", "`"):
                    pos += 1
                buf.append(line[pos])
                pos += 1
            if pos < n:
                pos += 1
        elif ch == "\\":
            if pos + 1 < n:
                buf.append(line[pos + 1])
                pos += 2
            else:
                # Trailing line-continuation backslash is not a delimiter character.
                pos += 1
                break
        else:
            buf.append(ch)
            pos += 1
    delim = "".join(buf)
    if delim or saw_quote:
        return delim, pos
    return None


def _scan_heredocs_line(
    line: str,
    stack: list[list[Any]],
) -> list[tuple[str, bool]]:
    """Scan one line carrying quote, `$'...'`, `${...}`, `$(...)`, and `$((...))` frames.

    Frames:
    - `["root", in_single, in_double, in_ansic]`
    - `["cmdsub", in_single, in_double, in_ansic, paren_depth]`
    - `["param", in_single, in_double, in_ansic]`
    - `["arith", paren_depth]`
    """
    found: list[tuple[str, bool]] = []
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        frame = stack[-1]
        kind = frame[0]
        if kind == "arith":
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == "(":
                frame[1] += 1
                i += 1
                continue
            if ch == ")":
                if frame[1] > 0:
                    frame[1] -= 1
                    i += 1
                elif i + 1 < n and line[i + 1] == ")":
                    stack.pop()
                    i += 2
                else:
                    # Unmatched single `)` means this was a nested subshell, not arithmetic.
                    stack.pop()
                    i += 1
                continue
            i += 1
            continue

        in_single = frame[1]
        in_double = frame[2]
        in_ansic = frame[3]
        if in_ansic:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == "'":
                frame[3] = False
            i += 1
            continue
        if in_single:
            if ch == "'":
                frame[1] = False
            i += 1
            continue
        if in_double:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == "$" and i + 1 < n and line[i + 1] == "(":
                if i + 2 < n and line[i + 2] == "(":
                    stack.append(["arith", 0])
                    i += 3
                else:
                    stack.append(["cmdsub", False, False, False, 1])
                    i += 2
                continue
            if ch == "$" and i + 1 < n and line[i + 1] == "{":
                stack.append(["param", False, False, False])
                i += 2
                continue
            if ch == '"':
                frame[2] = False
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch == "$" and i + 1 < n and line[i + 1] == "'":
            frame[3] = True
            i += 2
            continue
        if ch == "'":
            frame[1] = True
            i += 1
            continue
        if ch == '"':
            frame[2] = True
            i += 1
            continue
        if kind == "param":
            if ch == "$" and i + 1 < n and line[i + 1] == "{":
                stack.append(["param", False, False, False])
                i += 2
                continue
            if ch == "$" and i + 1 < n and line[i + 1] == "(":
                if i + 2 < n and line[i + 2] == "(":
                    stack.append(["arith", 0])
                    i += 3
                else:
                    stack.append(["cmdsub", False, False, False, 1])
                    i += 2
                continue
            if ch == "}":
                stack.pop()
                i += 1
                continue
            i += 1
            continue
        if ch == "#" and (i == 0 or line[i - 1] in (" ", "\t", ";", "|", "&", "(", ")")):
            break
        if ch == "$" and i + 1 < n and line[i + 1] == "{":
            stack.append(["param", False, False, False])
            i += 2
            continue
        if ch == "$" and i + 1 < n and line[i + 1] == "(":
            if i + 2 < n and line[i + 2] == "(":
                stack.append(["arith", 0])
                i += 3
            else:
                stack.append(["cmdsub", False, False, False, 1])
                i += 2
            continue
        if ch == "(" and i + 1 < n and line[i + 1] == "(":
            stack.append(["arith", 0])
            i += 2
            continue
        if kind == "cmdsub" and ch == "(":
            frame[4] += 1
            i += 1
            continue
        if kind == "cmdsub" and ch == ")":
            frame[4] -= 1
            if frame[4] <= 0:
                stack.pop()
            i += 1
            continue
        if ch == "<" and i + 1 < n and line[i + 1] == "<":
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
    return found


def _strip_heredocs_extract(command: str) -> tuple[str, list[str]]:
    """Strip heredoc bodies, returning `(cleaned_command, heredoc_bodies_in_order)`."""
    lines = command.splitlines()
    out: list[str] = []
    bodies: list[str] = []
    pending: list[tuple[str, bool, int, list[str]]] = []
    stack: list[list[Any]] = [["root", False, False, False]]
    for line in lines:
        if pending:
            delim, strip_tabs, slot, body_lines = pending[0]
            candidate = line.lstrip("\t") if strip_tabs else line
            if candidate == delim:
                pending.pop(0)
                bodies[slot] = "\n".join(body_lines)
            else:
                body_lines.append(line)
            continue
        out.append(line)
        for delim, strip_tabs in _scan_heredocs_line(line, stack):
            slot = len(bodies)
            bodies.append("")
            pending.append((delim, strip_tabs, slot, []))
    # Unterminated heredocs at EOF are still executed by bash with a warning.
    for _delim, _strip_tabs, slot, body_lines in pending:
        bodies[slot] = "\n".join(body_lines)
    return "\n".join(out), bodies


def strip_heredocs(command: str) -> str:
    """Remove heredoc body lines so embedded scripts/strings are not parsed as shell commands."""
    cleaned, _ = _strip_heredocs_extract(command)
    return cleaned


def _decode_ansic_escape(ch: str) -> str:
    return {
        "n": "\n",
        "r": "\r",
        "t": "\t",
        "v": "\v",
        "f": "\f",
        "a": "\a",
        "b": "\b",
        "'": "'",
        '"': '"',
        "\\": "\\",
    }.get(ch, ch)


def _consume_cmd_sub(cleaned: str, start: int, buf: list[str]) -> tuple[int, str, bool]:
    """Consume a balanced `$(...)` or `$((...))` at `start`.

    Returns `(end_idx, inner_text, is_pure_arithmetic)`.
    For `$((...))`, `is_pure_arithmetic` is True only if the outer `(` closes with
    adjacent `))` rather than a nested subshell `$((cmd1); cmd2)`.
    """
    n = len(cleaned)
    is_arith_prefix = start + 2 < n and cleaned[start + 2] == "("
    buf.append("$(")
    inner_start = start + 2
    i = inner_start
    depth = 1
    in_sq = False
    in_dq = False
    in_ansic = False
    # Track whether the `(` at `start + 2` closed BEFORE the final `)` (nested subshell!).
    second_paren_closed_early = False
    while i < n and depth > 0:
        ch = cleaned[i]
        if in_ansic:
            if ch == "\\" and i + 1 < n:
                buf.append(cleaned[i : i + 2])
                i += 2
            else:
                buf.append(ch)
                if ch == "'":
                    in_ansic = False
                i += 1
        elif in_sq:
            buf.append(ch)
            if ch == "'":
                in_sq = False
            i += 1
        elif in_dq:
            if ch == "\\" and i + 1 < n:
                buf.append(cleaned[i : i + 2])
                i += 2
            elif ch == "$" and i + 1 < n and cleaned[i + 1] == "(":
                i, _, _ = _consume_cmd_sub(cleaned, i, buf)
            else:
                buf.append(ch)
                if ch == '"':
                    in_dq = False
                i += 1
        else:
            if ch == "\\" and i + 1 < n:
                buf.append(cleaned[i : i + 2])
                i += 2
            elif ch == "#" and (i == inner_start or cleaned[i - 1] in (" ", "\t", "\n", ";", "|", "&", "(", ")")):
                while i < n and cleaned[i] != "\n":
                    buf.append(cleaned[i])
                    i += 1
            elif ch == "$" and i + 1 < n and cleaned[i + 1] == "'":
                in_ansic = True
                buf.append("$'")
                i += 2
            elif ch == "'":
                in_sq = True
                buf.append(ch)
                i += 1
            elif ch == '"':
                in_dq = True
                buf.append(ch)
                i += 1
            elif ch == "$" and i + 1 < n and cleaned[i + 1] == "(":
                i, _, _ = _consume_cmd_sub(cleaned, i, buf)
            elif ch == "(":
                depth += 1
                buf.append(ch)
                i += 1
            elif ch == ")":
                depth -= 1
                if is_arith_prefix and depth == 1 and (i + 1 >= n or cleaned[i + 1] != ")"):
                    second_paren_closed_early = True
                buf.append(ch)
                i += 1
            else:
                buf.append(ch)
                i += 1
    inner_end = i - 1 if depth == 0 else i
    inner = cleaned[inner_start:inner_end]
    is_pure_arith = is_arith_prefix and not second_paren_closed_early and depth == 0
    return i, inner, is_pure_arith


def _extract_cmd_subs_from_arith(arith_body: str) -> list[str]:
    """Extract any `$(...)` or backtick substitutions nested inside `$(( ... ))`."""
    found: list[str] = []
    i = 0
    n = len(arith_body)
    while i < n:
        ch = arith_body[i]
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch == "$" and i + 1 < n and arith_body[i + 1] == "(":
            tmp: list[str] = []
            i, inner, is_arith = _consume_cmd_sub(arith_body, i, tmp)
            if is_arith:
                found.extend(_extract_cmd_subs_from_arith(inner))
            elif inner.strip():
                found.append(inner)
            continue
        if ch == "`":
            tmp = []
            i, inner = _consume_backtick(arith_body, i, tmp, in_double_quote=False)
            if inner.strip():
                found.append(inner)
            continue
        i += 1
    return found


def _consume_backtick(
    cleaned: str,
    start: int,
    buf: list[str],
    *,
    in_double_quote: bool,
) -> tuple[int, str]:
    """Consume a backtick substitution starting at `start`, returning `(end_idx, inner)`."""
    n = len(cleaned)
    buf.append("`")
    inner: list[str] = []
    escapable = ("$", "`", "\\", '"') if in_double_quote else ("$", "`", "\\")
    i = start + 1
    while i < n:
        ch = cleaned[i]
        if ch == "\\" and i + 1 < n and cleaned[i + 1] in escapable:
            buf.append(cleaned[i : i + 2])
            inner.append(cleaned[i + 1])
            i += 2
        elif ch == "`":
            buf.append("`")
            i += 1
            break
        else:
            buf.append(ch)
            inner.append(ch)
            i += 1
    return i, "".join(inner)


def _tokenize_shell_full(command: str) -> list[tuple[str, str]]:
    """Quote-aware shell tokenizer yielding inline `OP`/`REDIR`/`REDIR_FD`/`WORD`/`CMDSUB`/`HEREDOC_BODY` tokens."""
    cleaned, heredoc_bodies = _strip_heredocs_extract(command)
    heredoc_idx = 0
    tokens: list[tuple[str, str]] = []
    buf: list[str] = []
    in_word = False
    word_quoted = False
    pending_cmdsubs: list[str] = []
    i = 0
    n = len(cleaned)

    def flush() -> None:
        nonlocal in_word, word_quoted
        if in_word:
            tokens.append(("WORD", "".join(buf)))
            buf.clear()
            in_word = False
            word_quoted = False
        if pending_cmdsubs:
            for sub in pending_cmdsubs:
                tokens.append(("CMDSUB", sub))
            pending_cmdsubs.clear()

    def record_cmdsub(inner: str, is_pure_arith: bool) -> None:
        if is_pure_arith:
            pending_cmdsubs.extend(_extract_cmd_subs_from_arith(inner))
        elif inner.strip():
            pending_cmdsubs.append(inner)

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
                if heredoc_idx < len(heredoc_bodies):
                    tokens.append(("HEREDOC_BODY", heredoc_bodies[heredoc_idx]))
                    heredoc_idx += 1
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
        elif ch == "$" and i + 1 < n and cleaned[i + 1] == "'":
            in_word = True
            word_quoted = True
            i += 2
            while i < n and cleaned[i] != "'":
                if cleaned[i] == "\\" and i + 1 < n:
                    buf.append(_decode_ansic_escape(cleaned[i + 1]))
                    i += 2
                else:
                    buf.append(cleaned[i])
                    i += 1
            if i < n:
                i += 1
        elif ch == "$" and i + 1 < n and cleaned[i + 1] == "(":
            in_word = True
            i, inner, is_pure_arith = _consume_cmd_sub(cleaned, i, buf)
            record_cmdsub(inner, is_pure_arith)
        elif ch == "`":
            in_word = True
            i, inner = _consume_backtick(cleaned, i, buf, in_double_quote=False)
            if inner.strip():
                pending_cmdsubs.append(inner)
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
                elif cleaned[i] == "$" and i + 1 < n and cleaned[i + 1] == "(":
                    i, inner, is_pure_arith = _consume_cmd_sub(cleaned, i, buf)
                    record_cmdsub(inner, is_pure_arith)
                elif cleaned[i] == "`":
                    i, inner = _consume_backtick(cleaned, i, buf, in_double_quote=True)
                    if inner.strip():
                        pending_cmdsubs.append(inner)
                else:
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


def _tokenize_shell(command: str) -> list[tuple[str, str]]:
    """Quote-aware shell tokenizer yielding ('OP'|'REDIR'|'REDIR_FD'|'WORD', text)."""
    return [
        (kind, val)
        for kind, val in _tokenize_shell_full(command)
        if kind not in ("CMDSUB", "HEREDOC_BODY")
    ]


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
                if cur == "--":
                    idx += 1
                    break
                if cur in ("-u", "--unset", "-C", "--chdir", "-S", "--split-string") and idx + 1 < n:
                    if cur in ("-S", "--split-string"):
                        # Unwrap simple `-S 'cmd args...'` inline.
                        split_words = words[idx + 1].split()
                        words = list(words[:idx]) + split_words + list(words[idx + 2 :])
                        n = len(words)
                        continue
                    idx += 2
                elif cur.startswith("-") or ENV_ASSIGN_RE.match(cur):
                    idx += 1
                else:
                    break
            continue
        if base == "timeout":
            idx += 1
            while idx < n and words[idx].startswith("-"):
                if words[idx] == "--":
                    idx += 1
                    break
                if words[idx] in ("-k", "--kill-after", "-s", "--signal") and idx + 1 < n:
                    idx += 2
                else:
                    idx += 1
            if idx < n:
                idx += 1
            if idx < n and words[idx] == "--":
                idx += 1
            continue
        if base == "nice":
            idx += 1
            while idx < n and words[idx].startswith("-"):
                cur = words[idx]
                if cur == "--":
                    idx += 1
                    break
                if cur in ("-n", "--adjustment") and idx + 1 < n:
                    idx += 2
                elif cur.startswith(("-n", "--adjustment=")) or cur[1:].isdigit():
                    idx += 1
                else:
                    break
            continue
        if base == "heavy":
            idx += 1
            while idx < n and words[idx].startswith("-"):
                if words[idx] == "--":
                    idx += 1
                    break
                if words[idx] in ("-m", "-n") and idx + 1 < n:
                    idx += 2
                else:
                    idx += 1
            continue
        return base, tuple(words[idx + 1 :])
    return None


def _inspect_shell_invocation(exe: str, args: tuple[str, ...]) -> tuple[str | None, bool]:
    """Return `(c_command_script, reads_commands_from_stdin)` for a shell wrapper invocation."""
    if exe not in SHELL_WRAPPERS:
        return None, False
    saw_c = False
    saw_s = False
    idx = 0
    n = len(args)
    while idx < n:
        arg = args[idx]
        if arg in ("--", "-"):
            idx += 1
            if saw_c:
                return (args[idx] if idx < n else None), False
            return None, (saw_s or idx >= n)
        if arg in ("-o", "+o", "-O", "+O", "--rcfile", "--init-file") and idx + 1 < n:
            idx += 2
            continue
        if arg.startswith("-") and len(arg) > 1:
            if not arg.startswith("--"):
                flags = arg[1:]
                if "c" in flags:
                    saw_c = True
                if "s" in flags:
                    saw_s = True
            idx += 1
            continue
        if arg.startswith("+") and len(arg) > 1:
            idx += 1
            continue
        # First non-option operand: `-c` command string, positional arg under `-s`, or script filename.
        if saw_c:
            return arg, False
        return None, saw_s
    return None, (not saw_c)


def _extract_subshell_script(exe: str, args: tuple[str, ...]) -> str | None:
    script, _ = _inspect_shell_invocation(exe, args)
    return script


def _parse_stream(
    command: str,
    *,
    inherited_loops: tuple[str, ...] = (),
    _depth: int = 0,
    _nested_scripts_out: list[tuple[str, tuple[str, ...]]] | None = None,
) -> list[CommandSegment | str]:
    """Parse shell command into `CommandSegment` entries plus `'('` / `')'` subshell scope markers."""
    tokens = _tokenize_shell_full(command)
    items: list[tuple[list[str], list[str], list[str], list[str]] | str] = []
    cur: list[str] = []
    cur_herestrings: list[str] = []
    cur_heredocs: list[str] = []
    cur_cmdsubs: list[str] = []
    skip_next_word = False
    capture_herestring = False

    def flush_item() -> None:
        nonlocal cur, cur_herestrings, cur_heredocs, cur_cmdsubs
        if cur or cur_herestrings or cur_heredocs or cur_cmdsubs:
            items.append((cur, cur_herestrings, cur_heredocs, cur_cmdsubs))
            cur = []
            cur_herestrings = []
            cur_heredocs = []
            cur_cmdsubs = []

    for kind, val in tokens:
        if kind == "REDIR_FD":
            continue
        if kind == "HEREDOC_BODY":
            if val.strip():
                cur_heredocs.append(val)
            continue
        if kind == "CMDSUB":
            cur_cmdsubs.append(val)
            continue
        if kind == "REDIR":
            skip_next_word = True
            capture_herestring = val == "<<<"
            continue
        if kind == "OP":
            skip_next_word = False
            capture_herestring = False
            flush_item()
            if val in ("(", ")"):
                items.append(val)
            continue
        if skip_next_word:
            if capture_herestring:
                cur_herestrings.append(val)
            skip_next_word = False
            capture_herestring = False
            continue
        cur.append(val)
    flush_item()

    loop_stack = list(inherited_loops)
    out: list[CommandSegment | str] = []

    for entry in items:
        if isinstance(entry, str):
            out.append(entry)
            continue
        words, herestrings, heredocs, cmdsubs = entry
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

        loops_now = tuple(loop_stack)
        sub_scripts: list[str] = list(cmdsubs)
        if not skip_rest and pos < len(words):
            unwrapped = _unwrap_command(words[pos:])
            if unwrapped is not None:
                exe, args = unwrapped
                out.append(CommandSegment(exe=exe, args=args, loops=loops_now))
                c_script, reads_stdin = _inspect_shell_invocation(exe, args)
                if c_script:
                    sub_scripts.append(c_script)
                if reads_stdin:
                    sub_scripts.extend(herestrings)
                    sub_scripts.extend(heredocs)

        if _depth < 3:
            for script in sub_scripts:
                if _nested_scripts_out is not None:
                    _nested_scripts_out.append((script, loops_now))
                out.append("(")
                out.extend(
                    _parse_stream(
                        script,
                        inherited_loops=loops_now,
                        _depth=_depth + 1,
                        _nested_scripts_out=_nested_scripts_out,
                    )
                )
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
    if seg.exe != "kill":
        return False
    args = seg.args
    for idx, a in enumerate(args):
        if a in ("-0", "-s0", "-n0", "-sSIG0"):
            return True
        if a in ("-s", "-n") and idx + 1 < len(args) and args[idx + 1] in ("0", "SIG0"):
            return True
    return False


def _is_passive_inspect(seg: CommandSegment) -> bool:
    if seg.exe in INSPECT_CMDS:
        return True
    if seg.exe == "git":
        parsed = _parse_git_invocation(seg.args, Path("."))
        if parsed is not None and parsed[1] in ("status", "log", "diff"):
            return True
    return False


def _detect_sleep_in_segments(segments: list[CommandSegment]) -> str | None:
    if not segments:
        return None

    for seg in segments:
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
        trailing = segments[idx + 1 :]
        if idx == 0 and trailing and all(_is_passive_inspect(s) for s in trailing):
            return f"polling sequence `sleep {' '.join(seg.args)}` before `{trailing[0].exe}`"
    return None


def detect_sleep_poll(command: str, *, _depth: int = 0) -> str | None:
    """Return a short reason if `command` contains a raw shell sleep/pgrep polling loop."""
    nested_scripts: list[tuple[str, tuple[str, ...]]] = []
    stream = _parse_stream(command, _depth=_depth, _nested_scripts_out=nested_scripts)
    segments = [item for item in stream if isinstance(item, CommandSegment)]
    hit = _detect_sleep_in_segments(segments)
    if hit is not None:
        return hit
    if _depth < 3:
        for script, loops in nested_scripts:
            sub_segs = parse_segments(script, inherited_loops=loops, _depth=_depth + 1)
            hit = _detect_sleep_in_segments(sub_segs)
            if hit is not None:
                return hit
    return None


def _is_dynamic_path(val: str) -> bool:
    return val.startswith("$") or "$(" in val or "`" in val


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
                val = args[idx + 1]
                if not _is_dynamic_path(val):
                    raw = Path(val).expanduser()
                    target_dir = raw.resolve() if raw.is_absolute() else (target_dir / raw).resolve()
            idx += 2
            continue
        if a.startswith("-C") and len(a) > 2:
            val = a[2:]
            if not _is_dynamic_path(val):
                raw = Path(val).expanduser()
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
    """Narrow pure-docs check: delegates to `suites.is_doc` (excludes `SKILL.md`, `agents/*`, `rules/*`)."""
    return suites.is_doc(path)


def is_pure_docs_merge(root: Path, branch: str | None, base_ref: str | None = None) -> bool:
    """True when `branch` changes only pure docs relative to `base_ref` and tree has no dirty code."""
    if not branch or suites.dirty_code(root):
        return False
    base = base_ref or "HEAD"
    cur_branch = suites.git(root, "rev-parse", "--abbrev-ref", "HEAD")
    if base == "HEAD" and cur_branch == branch:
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
            suites_py=SUITES_PATH,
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
    return MERGE_DENY_REASON.format(
        repo=checkout_root.name,
        detail=detail,
        suites_py=SUITES_PATH,
    )


def on_pre_tool_use(
    event: Mapping[str, Any],
    root: Path | None = None,
    *,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any] | None:
    source_env = os.environ if env is None else env
    if not is_guard_enabled(source_env):
        return None
    tool_name = str(event.get("tool_name") or "")
    if tool_name not in BASH_TOOLS:
        return None
    tool_input = event.get("tool_input") or {}
    if not isinstance(tool_input, Mapping):
        return None
    cmd = tool_input.get("command") or tool_input.get("cmd") or ""
    if not isinstance(cmd, str) or not cmd.strip():
        return None

    if not _is_truthy(source_env.get(ALLOW_SLEEP_ENV, "")):
        sleep_detail = detect_sleep_poll(cmd)
        if sleep_detail:
            return hook_utils.deny_pre_tool_use(
                SLEEP_DENY_REASON.format(detail=sleep_detail, job_wait=JOB_WAIT_PATH)
            )

    if not _is_truthy(source_env.get(ALLOW_MERGE_ENV, "")):
        cwd_raw = event.get("cwd")
        cwd = Path(str(cwd_raw)).resolve() if cwd_raw else (root or Path.cwd()).resolve()
        for target_dir, branch, checkout_base in find_squash_merges(cmd, cwd):
            reason = check_squash_merge(target_dir, branch, checkout_base)
            if reason:
                return hook_utils.deny_pre_tool_use(reason)

    return None


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return 0
    if not isinstance(event, dict):
        return 0
    ev_name = event.get("hook_event_name")
    if ev_name and ev_name != "PreToolUse":
        return 0
    output = on_pre_tool_use(event)
    if output is not None:
        json.dump(output, sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
