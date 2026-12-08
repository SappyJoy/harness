#!/usr/bin/env python3
"""PreToolUse (SubagentHandback) and SubagentStop hook for milestone runners: no "done"
without the full suites.

Acts only on a milestone-flow runner subagent (agent_type ending in `milestone-flow:runner`)
whose report says `Status: merged`, `gate` or `ready`: the message of its SubagentHandback call,
denied before it is delivered, or the last text of a runner that ended without one, blocked at
its stop (`handback.py` says why). Anything else gets no answer and no block: the user's own
sessions, a runner waiting on the user, a runner past its ceiling. It refuses at most MAX times
in a row per runner, so a runner that can't get the suites green still ends. Python standard
library only.
"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import handback  # noqa: E402
import suites  # noqa: E402

MAX = 3
STATUS = re.compile(r"^\s*Status:\s*(\w+)", re.M | re.I)


def claims_done(event):
    if not str(event.get("agent_type", "")).endswith("milestone-flow:runner"):
        return False
    report = handback.to_check(event, event.get("agent_transcript_path"))
    m = STATUS.search(report or "")
    return bool(m) and m.group(1).lower() in {"merged", "gate", "ready"}


def decide(event):
    """The block reason, or None to let the runner stop."""
    if not claims_done(event):
        return None
    root = Path(event["cwd"])
    gd = suites.git_dir(root)
    if gd is None or suites.passed(root):
        return None
    blocks = gd / suites.BLOCKS
    who = str(event.get("agent_id") or "")
    key, _, count = blocks.read_text().partition(" ") if blocks.exists() else ("", "", "0")
    n = int(count or 0) if key == who else 0  # the count is per runner
    if n >= MAX:
        return None
    blocks.write_text(f"{who} {n + 1}")
    me = Path(__file__).resolve().parent / "suites.py"
    return ("No record that the full suites passed on this commit. Run them through "
            f"`python3 {me} <full test command>` (it records the commit when the command "
            "exits 0), fix what fails, commit, and hand back again. If a suite cannot pass "
            "for a reason outside this milestone, say so in the Log and the report.")


def main():
    event = json.load(sys.stdin)
    reason = decide(event)
    if reason:
        print(json.dumps(handback.refusal(event, reason)))


if __name__ == "__main__":
    main()
