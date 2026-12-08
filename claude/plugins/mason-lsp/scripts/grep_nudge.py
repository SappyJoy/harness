#!/usr/bin/env python3
"""PostToolUse hook for Bash: the first `grep` or `rg` for one bare identifier in a
session, in a project mason-lsp covers, gets one line back: use LSP for that name.

The command has already run; the line is only added context. Strings, regexes, several
words, files outside the covered languages and any second grep get nothing.

Input: the hook's JSON on stdin. Output: additionalContext, or nothing. State: one
file per session in $CLAUDE_PLUGIN_DATA or the temp dir.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import sys
from pathlib import Path

import languages
import state

PLUGIN_ROOT = Path(os.environ.get("CLAUDE_PLUGIN_ROOT") or Path(__file__).resolve().parents[1])
IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
WITH_VALUE = {"-A", "-B", "-C", "-m", "-g", "-t", "-d", "-D", "--include", "--exclude",
              "--glob", "--type", "--max-count", "--context", "--exclude-dir", "--type-not",
              "--max-depth", "--replace", "--after-context", "--before-context"}
# Flags that take a value in rg but not in grep (grep -T is --initial-tab, grep -r recursive).
RG_WITH_VALUE = {"-T", "-r", "-j", "-M", "-E"}
# Patterns come from a file, so the command is not a search for one name.
PATTERN_FILE = ("-f", "--file")
NOTE = (
    "mason-lsp: `{name}` is a name in code. LSP answers what grep can't tell apart: "
    "findReferences on its definition for every use, goToDefinition for what it is, "
    "incomingCalls for who calls it. (Said once per session; the grep ran as usual.)"
)


def first_search(command: str) -> list[str] | None:
    """The first grep or rg that reads files (not a pipe filter), program first, else None."""
    try:
        lex = shlex.shlex(command, posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        tokens = list(lex)
    except ValueError:
        return None
    start, piped = 0, False
    for i, tok in enumerate(tokens + [";"]):
        if tok and set(tok) <= set("|&;()"):
            words = tokens[start:i]
            if words and Path(words[0]).name in ("grep", "rg", "egrep", "fgrep") and not piped:
                return words
            start, piped = i + 1, tok == "|"
    return None


def parse(words: list[str]) -> tuple[str, list[str]] | None:
    """(pattern, paths) of a search (program first), or None when the pattern is not one
    bare identifier."""
    with_value = WITH_VALUE | (RG_WITH_VALUE if Path(words[0]).name == "rg" else set())
    args, i, patterns, paths = words[1:], 0, [], []
    while i < len(args):
        a = args[i]
        if a in PATTERN_FILE or a.startswith("--file="):
            return None
        if a in ("-e", "--regexp") and i + 1 < len(args):
            patterns.append(args[i + 1])
            i += 2
        elif a.startswith("--regexp="):
            patterns.append(a.split("=", 1)[1])
            i += 1
        elif a in with_value:
            i += 2
        elif a.startswith("-") and a != "-":
            i += 1
        else:
            paths.append(a)
            i += 1
    if not patterns:
        if not paths:
            return None
        patterns, paths = paths[:1], paths[1:]
    if len(patterns) != 1:
        return None
    return (patterns[0], paths) if IDENTIFIER.fullmatch(patterns[0]) else None


def covered(paths: list[str], cwd: str, known: list[languages.Server]) -> bool:
    """Every named file is in a language whose server is installed; with none named, the
    project has such a language."""
    files = [p for p in paths if Path(p).suffix]
    if files:
        exts = {e for s in known if languages.installed(s.binary) for e in s.extensions}
        return all(Path(p).suffix.lower() in exts for p in files)
    return bool(languages.survey(languages.project_files(Path(cwd)), known).ready)


def main() -> None:
    try:
        event = json.load(sys.stdin)
    except json.JSONDecodeError:
        return
    if event.get("tool_name") != "Bash":
        return
    args = first_search(str((event.get("tool_input") or {}).get("command") or ""))
    found = parse(args) if args else None
    if not found:
        return
    marker = state.folder("grep-nudge") / state.safe_name(str(event.get("session_id")))
    cwd = event.get("cwd") or os.getcwd()
    seen = state.read_json(marker, {})
    if seen == 1 or (isinstance(seen, dict) and cwd in seen.get("no_code", [])):
        return
    try:
        known = languages.servers(PLUGIN_ROOT / ".lsp.json")
    except (OSError, ValueError, KeyError):
        return
    if not covered(found[1], cwd, known):
        if not [p for p in found[1] if Path(p).suffix]:  # the project survey is the costly part
            no_code = seen.get("no_code", []) if isinstance(seen, dict) else []
            state.write_json(marker, {"no_code": no_code + [cwd]})
        return
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PostToolUse", "additionalContext": NOTE.format(name=found[0])}}))
    state.write_json(marker, 1)


if __name__ == "__main__":
    main()
