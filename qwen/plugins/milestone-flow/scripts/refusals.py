#!/usr/bin/env python3
"""Auto mode refusals in a transcript: counts only, never the content of a call.

  refusals.py TRANSCRIPT.jsonl     the counts of its last turn, as JSON

A tool result is, by the denial kind the client records on it:
  refused  auto mode's check gave no verdict (`automode-unavailable`, `automode-parsing-error`)
           or its request was refused by the safety safeguard: the call is denied unasked,
           and after ten in a row the agent stops;
  blocked  the check judged the call dangerous (`automode-blocked`): a normal "no";
  none     approved, plain, or denied by the user or a permission rule.

The last turn is what follows the last real prompt of the user (a tool result, a meta
entry and a task notice are not one). Only the tail of a big file is read.
"""

import json
import os
import sys
from pathlib import Path

TAIL_BYTES = 300_000
REFUSED_KINDS = {"automode-unavailable", "automode-parsing-error"}
BLOCKED_KINDS = {"automode-blocked"}
SAFEGUARD = "refused by the safety safeguard"
STOP_AT = 10  # refusals in a row after which the agent stops
HINT = "qwen --approval-mode default"


def result_text(block: dict) -> str:
    content = block.get("content")
    if isinstance(content, str):
        return content
    return "".join(str(b.get("text", "")) for b in content or [] if isinstance(b, dict))


def tool_results(entry: dict) -> list[dict]:
    """The tool results of a 0.x `tool_result` entry, as blocks with content and is_error."""
    if entry.get("type") != "tool_result":
        return []
    message = entry.get("message")
    parts = message.get("parts") if isinstance(message, dict) else None
    out = []
    for p in parts if isinstance(parts, list) else []:
        if not isinstance(p, dict) or not isinstance(p.get("functionResponse"), dict):
            continue
        resp = p["functionResponse"].get("response")
        if isinstance(resp, dict):
            error = resp.get("error")
            content = error if error is not None else resp.get("output", "")
            out.append({"type": "tool_result", "tool_use_id": p["functionResponse"].get("id"),
                        "content": content, "is_error": error is not None})
        else:
            out.append({"type": "tool_result", "tool_use_id": p["functionResponse"].get("id"),
                        "content": resp, "is_error": False})
    return out


def classify(entry: dict) -> str | None:
    """"refused", "blocked" or None for an entry holding a tool result."""
    results = tool_results(entry)
    if not results:
        return None
    kind = entry.get("toolDenialKind")
    if kind in REFUSED_KINDS:
        return "refused"
    if kind in BLOCKED_KINDS:
        return "blocked"
    if any(b.get("is_error") and SAFEGUARD in result_text(b)[:400] for b in results):
        return "refused"
    return None


def is_prompt(entry: dict) -> bool:
    """A real prompt of the user: text, not a tool result or an injected notice."""
    if entry.get("type") != "user" or entry.get("provenance") not in (None, "real_user"):
        return False
    message = entry.get("message")
    parts = message.get("parts") if isinstance(message, dict) else None
    texts = [str(b.get("text", "")) for b in parts or [] if isinstance(b, dict) and "text" in b]
    return any(is_typed(t) for t in texts)


def is_typed(text: str) -> bool:
    """Text the user typed: a slash command or `!` input counts, a task notice and an interrupt don't."""
    text = text.strip()
    if text.startswith(("<command-", "<bash-input>")):
        return True
    return bool(text) and not text.startswith(("<", "[Request interrupted"))


def last_turn(lines) -> dict:
    """{"refused", "blocked", "run" (refusals in a row at the end), "stopped", "last" (the
    timestamp of the last refusal)} for the lines of a transcript."""
    refused = blocked = run = 0
    last = None
    for line in lines:
        if "toolDenialKind" not in line and SAFEGUARD not in line and '"user"' not in line and '"tool_result"' not in line:
            continue
        try:
            entry = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if not isinstance(entry, dict) or entry.get("type") not in ("user", "tool_result"):
            continue
        if is_prompt(entry):
            refused = blocked = run = 0
            last = None
            continue
        kind = classify(entry)
        if kind == "refused":
            refused, run, last = refused + 1, run + 1, entry.get("timestamp")
        elif kind == "blocked":
            blocked, run = blocked + 1, 0
        elif tool_results(entry):
            run = 0
    return {"refused": refused, "blocked": blocked, "run": run, "stopped": run >= STOP_AT, "last": last}


def read(path: Path) -> dict:
    try:
        with path.open("rb") as f:
            f.seek(0, os.SEEK_END)
            start = max(0, f.tell() - TAIL_BYTES)
            f.seek(start)
            lines = f.read().decode(errors="replace").split("\n")
    except OSError:
        return last_turn([])
    return last_turn(lines[1:] if start else lines)


if __name__ == "__main__":
    print(json.dumps(read(Path(sys.argv[1])) if len(sys.argv) == 2 else {"usage": "refusals.py TRANSCRIPT"}))
