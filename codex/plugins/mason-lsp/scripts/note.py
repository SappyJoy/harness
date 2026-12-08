#!/usr/bin/env python3
"""Point Codex to the Mason servers available for this project's languages."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import languages
import switches

PLUGIN_ROOT = Path(os.environ.get("PLUGIN_ROOT") or Path(__file__).resolve().parents[1])
EVENTS = ("SessionStart", "SubagentStart")
HOW = (
    "Use the mason-lsp code-navigation skill for symbol lookups in {them}. "
    "Its CLI supports definition, hover, references, and callers. Use grep for text search."
)


def _files(n: int) -> str:
    return f"{n} file" if n == 1 else f"{n} files"


def render(found: languages.Survey) -> str | None:
    lines = []
    if found.ready:
        listed = ", ".join(f"{lang.name} ({lang.server.name}, {_files(lang.files)})"
                           for lang in found.ready if lang.server)
        them = "these languages" if len(found.ready) > 1 else found.ready[0].name
        lines += [f"mason-lsp: installed language servers cover this project's {listed}.",
                  HOW.format(them=them)]
    for lang in found.missing:
        assert lang.server
        lines.append(
            f"mason-lsp: {lang.name} ({_files(lang.files)}) has no server installed, so LSP calls on it "
            f"fail. The Mason command is `:MasonInstall {lang.server.package}`.")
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
        known = languages.servers(PLUGIN_ROOT / "servers.json")
    except (OSError, ValueError, KeyError):
        return
    text = render(languages.survey(languages.project_files(root), known))
    if text:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": name, "additionalContext": text}}))


if __name__ == "__main__":
    main()
