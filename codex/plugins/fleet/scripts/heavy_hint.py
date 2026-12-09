#!/usr/bin/env python3
"""Remind Codex to use the installed GPU or RAM lock at session and subagent start."""
import json
import shutil
import sys
from pathlib import Path

NOTE = """\
This machine shares GPU time and RAM between sessions through `heavy`. Run a job that \
uses the GPU (training, inference, a model server, CUDA tests) as `heavy -g [-m SIZE] <cmd>`, \
and any job that needs a lot of RAM as `heavy -m SIZE <cmd>`: it waits its turn, in order, \
and says who holds the lock, so never ask the user whether the GPU is free. When the queue here \
is long, check the fleet skill for other training machines. Start queued or long-running jobs \
in a persistent shell session and poll its output without blocking the turn. Never stop or \
signal a process you didn't start."""


SKIP_SUBAGENT_TYPES = frozenset({
    "milestone-evaluator",
    "milestone-reviewer",
    "think-context",
    "think-research",
    "research",
    "explorer",
})


def installed() -> bool:
    heavy = shutil.which("heavy") or str(Path.home() / ".local" / "bin" / "heavy")
    return Path(heavy).is_file() and shutil.which("nvidia-smi") is not None


def should_inject(event: dict) -> bool:
    """Inject at SessionStart and for execution subagents; skip read-only/review/research subagents."""
    name = event.get("hook_event_name")
    if name == "SessionStart":
        return True
    if name != "SubagentStart":
        return False
    agent_type = str(event.get("agent_type") or "").strip().lower()
    return agent_type not in SKIP_SUBAGENT_TYPES


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return 0
    if isinstance(event, dict) and should_inject(event) and installed():
        name = event.get("hook_event_name")
        print(json.dumps({"hookSpecificOutput": {"hookEventName": name, "additionalContext": NOTE}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
