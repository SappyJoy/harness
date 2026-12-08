#!/usr/bin/env python3
"""Supply the user's coding rules at the start of a local Codex session."""

import json
import sys
from pathlib import Path


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except (ValueError, TypeError):
        return 0
    if event.get("hook_event_name") != "SessionStart":
        return 0
    rules = (Path(__file__).resolve().parents[1] / "rules.md").read_text()
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "SessionStart",
        "additionalContext": "Personal coding rules from the coding-principles plugin:\n" + rules,
    }}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
