#!/usr/bin/env python3
"""SessionStart and SubagentStart (runners) hook: on a machine with `heavy` and a GPU, tell
Qwen to run GPU and big-memory jobs through `heavy`, so sessions wait for each other instead
of the user saying "the GPU is free". Silent anywhere else. Python standard library only.

Input: the hook event as JSON on stdin. Output: hook JSON on stdout, or nothing.
"""
import json
import shutil
import sys
from pathlib import Path

NOTE = """\
This machine shares one GPU and its RAM between sessions through `heavy`. Run a job that \
uses the GPU (training, inference, a model server, CUDA tests) as `heavy -g [-m SIZE] <cmd>`, \
and any job that needs a lot of RAM as `heavy -m SIZE <cmd>`: it waits its turn, in order, \
and says who holds the lock, so never ask the user whether the GPU is free. When the queue here \
is long, check the `fleet` skill for other GPU machines you have configured (and run \
`fleet status` to see which cards are free). Anything that \
may queue or run long goes in the background (the run_shell_command tool's is_background) and you \
wait for its notice; no foreground call waits longer than about 4 minutes. Never stop or \
signal a process you didn't start."""


def installed() -> bool:
    heavy = shutil.which("heavy") or str(Path.home() / ".local" / "bin" / "heavy")
    return Path(heavy).is_file() and shutil.which("nvidia-smi") is not None


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return 0
    name = event.get("hook_event_name") if isinstance(event, dict) else None
    if name in ("SessionStart", "SubagentStart") and installed():
        print(json.dumps({"hookSpecificOutput": {"hookEventName": name, "additionalContext": NOTE}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
