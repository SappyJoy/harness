#!/usr/bin/env python3
"""PostToolUse and PostToolUseFailure hook for the LSP tool: when a mason-lsp server
couldn't start because its binary isn't installed (exit code 127), tell Claude which
mason package to suggest to the user.

Input: the hook's JSON on stdin. Output: additionalContext, or nothing.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

import languages

PLUGIN_ROOT = Path(os.environ.get("CLAUDE_PLUGIN_ROOT") or Path(__file__).resolve().parents[1])
CRASH = re.compile(r"plugin:mason-lsp:([\w.-]+)\"? crashed with exit code 127")


def missing_server(event: dict) -> str | None:
    """The mason-lsp server the LSP call found missing, or None."""
    if event.get("tool_name") != "LSP":
        return None
    text = " ".join(str(event.get(k) or "") for k in ("error", "tool_response"))
    m = CRASH.search(text)
    return m[1] if m else None


def note(server: languages.Server) -> str:
    return (f"mason-lsp: the {server.name} language server isn't installed, so LSP calls on its files "
            f"fail. Suggest the user run `:MasonInstall {server.package}` in nvim, then restart Claude "
            "Code. Until then, use grep and Read for these files.")


def main() -> None:
    try:
        event = json.load(sys.stdin)
    except json.JSONDecodeError:
        return
    name = missing_server(event)
    if not name:
        return
    try:
        known = {s.name: s for s in languages.servers(PLUGIN_ROOT / ".lsp.json")}
    except (OSError, ValueError, KeyError):
        return
    if name in known:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": event.get("hook_event_name", "PostToolUse"),
            "additionalContext": note(known[name]),
        }}))


if __name__ == "__main__":
    main()
