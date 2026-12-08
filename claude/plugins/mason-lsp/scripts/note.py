#!/usr/bin/env python3
"""SessionStart and SubagentStart hook: tell Claude which of the project's languages
have a language server ready, and when the LSP tool beats grep and Read.

Input: the hook's JSON on stdin (its event name and cwd). Output: additionalContext for
that event, or nothing when the lever is off or the project has no code. A language
whose server isn't installed gets a `:MasonInstall` suggestion for the user; a code
language mason-lsp doesn't cover yet gets a suggestion to add it.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import languages
import switches

PLUGIN_ROOT = Path(os.environ.get("CLAUDE_PLUGIN_ROOT") or Path(__file__).resolve().parents[1])
EVENTS = ("SessionStart", "SubagentStart")
HOW = (
    "Use LSP for code in {them} before grep and Read:\n"
    "- what a name is, its type or its signature: hover or goToDefinition, instead of reading "
    "the file around it;\n"
    "- every use of a field, method, class or function, above all one with a common name that "
    "grep can't tell apart: findReferences on its definition;\n"
    "- who calls a function: incomingCalls.\n"
    "Grep stays right for text that isn't a symbol: strings, comments, config keys. If the LSP "
    "tool isn't loaded, load it with ToolSearch (`select:LSP`)."
)


def _files(n: int) -> str:
    return f"{n} file" if n == 1 else f"{n} files"


def render(found: languages.Survey) -> str | None:
    lines = []
    if found.ready:
        listed = ", ".join(f"{lang.name} ({lang.server.name}, {_files(lang.files)})"
                           for lang in found.ready if lang.server)
        them = "these languages" if len(found.ready) > 1 else found.ready[0].name
        lines += [f"mason-lsp: language servers behind the LSP tool cover this project's {listed}.",
                  HOW.format(them=them)]
    for lang in found.missing:
        assert lang.server
        lines.append(
            f"mason-lsp: {lang.name} ({_files(lang.files)}) has no server installed, so LSP calls on it "
            f"fail. Suggest the user run `:MasonInstall {lang.server.package}` in nvim, then restart "
            "Claude Code.")
    for lang in found.uncovered:
        package = languages.PACKAGES_TO_ADD.get(lang.name)
        if package:
            lines.append(
                f"mason-lsp: it has no server for {lang.name} ({_files(lang.files)}) yet. Suggest the user "
                f"add one to mason-lsp (mason package `{package}`).")
    return "\n".join(lines) or None


def main() -> None:
    if not switches.on("NOTE"):
        return
    try:
        event = json.load(sys.stdin)
    except json.JSONDecodeError:
        return
    name = event.get("hook_event_name")
    if name not in EVENTS:
        return
    root = Path(event.get("cwd") or os.getcwd())
    try:
        known = languages.servers(PLUGIN_ROOT / ".lsp.json")
    except (OSError, ValueError, KeyError):
        return
    text = render(languages.survey(languages.project_files(root), known))
    if text:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": name, "additionalContext": text}}))


if __name__ == "__main__":
    main()
