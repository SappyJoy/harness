#!/usr/bin/env python3
"""milestone-flow board, the Week: the facts behind the Week section of nvim's control
board (optional status board), apart from board.py because reading a week of
transcripts and git history is slower than the board's own refresh.

  week.py --json   the last seven days, as one JSON object:
    days        the seven dates, oldest first, today last
    tokens      {"total", "projects": [{"name", "days": [7 numbers], "total"}], "top_prompt"}
    windows     [{"account", "kind": "5h" | "7d", "pct", "resets_at"}], oldest first
    milestones  [{"project", "count"}] finished in the week, from the archive's git dates
    growth      [{"name", "path", ...growth.py}] for each milestone-flow project
    waits       {"kinds": [{"kind", "count", "seconds"}], the top three by time, "count",
                "seconds", "since"}: where sessions waited for the user (waits.py's log;
                one wait counts at most WAIT_CAP seconds, trial folders left out)

For tests: --home DIR (default: the home folder), --cache DIR (default: $XDG_CACHE_HOME
or ~/.cache), --now EPOCH_SECONDS. Reads only; writes its caches under <cache>/claude-board/.
"""

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import board
import growth
import tokens

DAYS = 7
SAME_WINDOW = 600  # seconds: resets_at of one window varies a little between sessions
OTHER = "other"
WAIT_CAP = 3600  # seconds: a session left overnight is not an hour of friction each hour
TOP_WAITS = 3


def day_of(epoch: float) -> str:
    return datetime.fromtimestamp(epoch).strftime("%Y-%m-%d")


def last_days(now: float) -> list[str]:
    today = datetime.fromtimestamp(now)
    return [(today - timedelta(days=n)).strftime("%Y-%m-%d") for n in range(DAYS - 1, -1, -1)]


def known_projects(home: Path, configs: list[Path]) -> dict[str, Path]:
    """The milestone-flow projects this machine has seen, as the board lists them."""
    found = {}
    for cwd in {c for config in configs for c in board.transcript_cwds(config)}:
        root = board.find_root(cwd)
        if board.uses_method(root) and not board.is_scratch(root, home, configs):
            found[str(root)] = root
    return found


def token_week(home: Path, configs: list[Path], cache: Path, now: float, days: list[str]) -> dict:
    def project_of(cwd: str) -> str:
        if not cwd:
            return OTHER
        root = board.find_root(cwd)
        return OTHER if board.is_scratch(root, home, configs) else root.name

    calls = tokens.messages([c / "projects" for c in configs], cache, now, project_of)
    per_project: dict[str, list[int]] = {}
    per_prompt: dict[str, dict] = {}
    for call in calls:
        day = day_of(call["ts"])
        if day not in days:
            continue
        counts = per_project.setdefault(call["project"], [0] * DAYS)
        counts[days.index(day)] += call["tokens"]
        if call["prompt_key"]:
            prompt = per_prompt.setdefault(
                call["prompt_key"], {"project": call["project"], "text": call["prompt"], "tokens": 0}
            )
            prompt["tokens"] += call["tokens"]
    rows = sorted(
        ({"name": n, "days": d, "total": sum(d)} for n, d in per_project.items()),
        key=lambda r: (r["name"] == OTHER, -r["total"], r["name"]),
    )
    return {
        "total": sum(r["total"] for r in rows),
        "projects": rows,
        "top_prompt": max(per_prompt.values(), key=lambda p: p["tokens"], default=None),
    }


def plan_windows(configs: list[Path], cache: Path, now: float) -> list[dict]:
    """The plan windows of the week, from the status line's history and its current files,
    one per window with the highest percentage seen."""
    oldest = now - DAYS * 86400
    found = []
    for config in configs:
        key = board.account_key(config)
        lines = []
        try:
            lines = (cache / "claude-board" / "windows" / key).read_text().splitlines()
        except OSError:
            pass
        current = board.usage(cache, key)
        lines += [f"{k} {w['pct']} {w['resets_at']}" for k, w in (("5h", current["five_hour"]), ("7d", current["seven_day"])) if w]
        windows: list[dict] = []
        for line in lines:
            parts = line.split()
            if len(parts) != 3 or parts[0] not in ("5h", "7d") or not all(p.isdigit() for p in parts[1:]):
                continue
            kind, pct, resets = parts[0], int(parts[1]), int(parts[2])
            if resets < oldest:
                continue
            same = next(
                (w for w in windows if w["kind"] == kind and abs(w["resets_at"] - resets) < SAME_WINDOW), None
            )
            if same:
                same["pct"] = max(same["pct"], pct)
            else:
                windows.append({"account": board.account_label(key), "kind": kind, "pct": pct, "resets_at": resets})
        found += windows
    return sorted(found, key=lambda w: w["resets_at"])


def finished(root: Path, now: float) -> int:
    """Milestones whose file reached the archive in the last seven days."""
    since = datetime.fromtimestamp(now - DAYS * 86400).astimezone().isoformat()
    try:
        done = subprocess.run(
            ["git", "-C", str(root), "log", growth.main_ref(root) or "HEAD", "--no-renames", "--diff-filter=A", f"--since={since}",
             "--name-only", "--format=", "--", ".agent/archive"],
            capture_output=True, text=True, timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return 0
    names = {
        line for line in done.stdout.splitlines()
        if line.count("/") == 2 and line.startswith(".agent/archive/M") and line.endswith(".md")
    }
    return len(names)


def wait_week(home: Path, configs: list[Path], cache: Path, now: float, days: list[str]) -> dict:
    """The week's waits from waits.py's day files, by kind."""
    kinds: dict[str, dict] = {}
    since = None
    oldest = now - DAYS * 86400
    for day in dict.fromkeys(days + [day_of(oldest)]):  # filed by the day it began; once each (DST)
        try:
            lines = (cache / "claude-board" / "waits" / f"{day}.tsv").read_text().splitlines()
        except OSError:
            continue
        for line in lines:
            parts = line.split("\t")
            if len(parts) != 4 or not all(p.isdigit() for p in parts[:2]):
                continue
            start, seconds, kind, root = int(parts[0]), int(parts[1]), parts[2], parts[3]
            if start < oldest or board.is_scratch(Path(root), home, configs):
                continue
            since = start if since is None else min(since, start)
            k = kinds.setdefault(kind, {"kind": kind, "count": 0, "seconds": 0})
            k["count"] += 1
            k["seconds"] += min(seconds, WAIT_CAP)
    ranked = sorted(kinds.values(), key=lambda k: (-k["seconds"], -k["count"], k["kind"]))
    return {
        "kinds": ranked[:TOP_WAITS],
        "count": sum(k["count"] for k in ranked),
        "seconds": sum(k["seconds"] for k in ranked),
        "since": since,
    }


def collect(home: Path, cache: Path, now: float) -> dict:
    configs = board.accounts(home)
    days = last_days(now)
    projects = known_projects(home, configs)
    out_cache = cache / "claude-board"
    return {
        "days": days,
        "tokens": token_week(home, configs, out_cache, now, days),
        "windows": plan_windows(configs, cache, now),
        "waits": wait_week(home, configs, cache, now, days),
        "milestones": [
            {"project": r.name, "count": finished(r, now)} for _, r in sorted(projects.items(), key=lambda kv: kv[1].name)
        ],
        "growth": [
            {"name": r.name, "path": str(r), **g}
            for _, r in sorted(projects.items(), key=lambda kv: kv[1].name)
            if (g := growth.growth(r, now, out_cache))
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--json", action="store_true", required=True)
    parser.add_argument("--home", type=Path, default=Path.home())
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--now", type=float, default=None)
    args = parser.parse_args()
    cache = args.cache or Path(os.environ.get("XDG_CACHE_HOME") or args.home / ".cache")
    now = args.now if args.now is not None else time.time()
    board.emit(json.dumps(collect(args.home, cache, now), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
