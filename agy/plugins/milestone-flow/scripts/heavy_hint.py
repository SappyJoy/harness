#!/usr/bin/env python3
"""SessionStart hook: on a machine with `heavy` and a GPU, remind top-level chats and `self`
execution workers to run GPU and big-memory jobs through `heavy`.

Skips read-only/research/review subagents (`milestone-reviewer`, `milestone-evaluator`,
`think-context`, `think-research`, `research`, etc.) to cut turn-1 subagent prompt overhead.
"""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import sys

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import hook_utils  # noqa: E402

NOTE = """\
This machine shares one GPU and its RAM between sessions through `heavy`. Run a job that \
uses the GPU (training, inference, a model server, CUDA tests) as `heavy -g [-m SIZE] <cmd>`, \
and any job that needs a lot of RAM as `heavy -m SIZE <cmd>`: it waits its turn, in order, \
and says who holds the lock, so never ask the user whether the GPU is free. When the queue here \
is long, check the `fleet` skill for other GPU machines you have configured (and run \
`fleet status` to see which cards are free). Anything that \
may queue or run long goes in the background (`run_command` with `WaitMsBeforeAsync: 500`) and you \
wait for its notice; no foreground call waits longer than about 4 minutes. Never stop or \
signal a process you didn't start."""


def installed() -> bool:
    heavy = shutil.which("heavy") or str(Path.home() / ".local" / "bin" / "heavy")
    return Path(heavy).is_file() and shutil.which("nvidia-smi") is not None


def should_inject(event: dict) -> bool:
    """Inject in top-level chats and `self` execution workers; skip read-only/research subagents."""
    if not hook_utils.is_subagent(event):
        return True
    return hook_utils.subagent_type(event) == "self"


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return 0
    if not isinstance(event, dict) or event.get("hookEventName") != "SessionStart":
        return 0
    if should_inject(event) and installed():
        print(json.dumps(hook_utils.inject(NOTE)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
