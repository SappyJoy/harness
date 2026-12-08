#!/usr/bin/env python3
"""How long a session has run: its start and its compactions, from its transcript.

  long_sessions.py TRANSCRIPT.jsonl    {"started": epoch seconds or null, "compactions": n}

Counts only, never content. The start is the first timestamp in the first lines; a
compaction is a `compact_boundary` system entry (research 2026-10-30: the apartment
session had 19 over 9 days; cost per turn did not grow with them, so the board only says
"a fresh session is a clean break", no savings).
"""

import json
import re
import sys
from datetime import datetime
from pathlib import Path

DAYS = 3  # a main session this old is flagged
COMPACTIONS = 4  # with this many compactions the board suggests a fresh one
HEAD_LINES = 40  # the first lines may lack a timestamp
MARK = re.compile(rb'"subtype":\s*"compact_boundary"')


def read(path: Path) -> dict:
    started, compactions = None, 0
    try:
        with path.open("rb") as f:
            for n, line in enumerate(f):
                if started is None and n < HEAD_LINES and b'"timestamp"' in line:
                    started = stamp(line)
                if MARK.search(line) and is_compaction(line):
                    compactions += 1
    except OSError:
        pass
    return {"started": started, "compactions": compactions}


def is_compaction(line: bytes) -> bool:
    try:
        entry = json.loads(line)
    except (ValueError, RecursionError):
        return False
    return isinstance(entry, dict) and entry.get("type") == "system" and entry.get("subtype") == "compact_boundary"


def stamp(line: bytes) -> float | None:
    try:
        text = json.loads(line).get("timestamp")
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except (ValueError, AttributeError, RecursionError, TypeError):
        return None


def flag(found: dict, now: float) -> dict | None:
    """{"days", "compactions", "fresh"} for a session to flag, else None."""
    days = max(0, int((now - found["started"]) // 86400)) if found["started"] is not None else 0
    if days < DAYS and found["compactions"] < COMPACTIONS:
        return None
    return {"days": days, "compactions": found["compactions"], "fresh": found["compactions"] >= COMPACTIONS}


if __name__ == "__main__":
    print(json.dumps(read(Path(sys.argv[1])) if len(sys.argv) == 2 else {"usage": "long_sessions.py TRANSCRIPT"}))
