#!/usr/bin/env python3
"""milestone-flow board: what Qwen sessions and projects need from the user.

The facts behind nvim's control board (optional status board): plan usage
per account, the Qwen sessions running now, the milestone runners working (what each is
doing, from its transcript: runner_status.py), what waits for the user (sessions asking
for an answer, reviews, branches background sessions handed off (land.py), Waiting on
you lines), and every milestone-flow project this
machine has seen.

  board.py --json             all of it, as one JSON object
  board.py --tail SESSION_ID  the last messages of a session, as text (a preview)

For tests: --home DIR (default: the home folder), --cache DIR (default:
$XDG_CACHE_HOME or ~/.cache), --agents-json FILE (a JSON object {account: [session,
...]} in place of the live-session scan), --now EPOCH_SECONDS.

An account is a Qwen Code config folder: ~/.qwen (named "qwen"). The live sessions come
from the chats' .runtime.json sidecars (a pid alive on this host); what waits for the
user's answer comes from waits.py's open waits. Reads only; changes nothing.
"""

import argparse
import json
import math
import os
import re
import socket
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # python3 -I leaves it out
import land  # noqa: E402
import machine_lock  # noqa: E402
import long_sessions  # noqa: E402
import refusals  # noqa: E402
import runner_status  # noqa: E402

REVIEW_HEADING = re.compile(r"^# Review: (M\d+) (?:🚦 )?(.*?)\s*$")
MILESTONE_HEADING = re.compile(r"^# (M\d+) ?(🚦)? ?(.*?)\s*$")
MIRRORED_REVIEW = re.compile(r"^(?:Review|Try) M\d+\b")  # a review's line in Waiting on you
SESSION_CWD = re.compile(r'"cwd":\s*"([^"]+)"')
CWD_SEARCH_LINES = 40  # a transcript's first lines may lack a cwd
TAIL_BYTES = 300_000
TAIL_MESSAGES = 12
TAIL_WIDTH = 400
BUSY_SECONDS = 120  # a transcript touched this recently: its session is working


def accounts(home: Path) -> list[Path]:
    """The Qwen Code 0.x account: ~/.qwen. (~/.qwen-preview is another product with
    another transcript shape, not an account of this one.)"""
    return [d for d in [home / ".qwen"] if d.is_dir()]


def account_key(config_dir: Path) -> str:
    return config_dir.name.lstrip(".")


def account_label(key: str) -> str:
    return key.removeprefix("claude-").removeprefix("qwen-")


def read_text(path: Path) -> str:
    """A file's text as nvim reads it: a bad byte becomes U+FFFD (the rest of the file
    still counts) and a lone CR stays in its line (Path.read_text would end the line)."""
    return path.read_bytes().decode(errors="replace")


def read_json(path: Path) -> dict | None:
    """The JSON object in a file, or None: a missing file, bad text, JSON nested too
    deep and JSON that isn't an object all count as no data."""
    try:
        data = json.loads(read_text(path))
    except (OSError, ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def as_text(value) -> str:
    """A field that should be text; anything else is empty."""
    return value if isinstance(value, str) else ""


def as_number(value) -> float:
    """A field that should be a number; anything else (or too big for a float) is 0."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    try:
        number = float(value)
    except OverflowError:
        return 0.0
    return number if math.isfinite(number) else 0.0


def split_lines(content: str) -> list[str]:
    """Lines as nvim counts them: only a newline ends one (str.splitlines also splits on
    U+2028, form feeds and others, which would shift the line numbers)."""
    return [line.removesuffix("\r") for line in content.split("\n")]


# ---- plan usage -------------------------------------------------------------------


def usage(cache: Path, key: str) -> dict:
    """The saved windows of an account: line 1 is the 5-hour one, line 2 the 7-day one
    (written by the status line), each "PERCENT RESETS_AT"."""
    try:
        lines = (cache / "claude-usage" / key).read_text().splitlines()
    except (OSError, ValueError):
        lines = []
    windows = []
    for line in lines[:2]:
        parts = line.split()
        ok = len(parts) == 2 and all(p.isascii() and p.isdigit() for p in parts)
        windows.append({"pct": int(parts[0]), "resets_at": int(parts[1])} if ok else None)
    windows += [None] * (2 - len(windows))
    return {"five_hour": windows[0], "seven_day": windows[1]}


# ---- sessions ---------------------------------------------------------------------


def list_agents(config_dir: Path, fake: dict | None) -> list[dict]:
    """The live sessions of one account: the chats' .runtime.json sidecars whose pid is
    alive on this host, or the fake list of a test. A transcript touched within
    BUSY_SECONDS means the session works; waits.py's open waits say when it asks."""
    key = account_key(config_dir)
    if fake is not None:
        return fake.get(key, [])
    host = socket.gethostname()
    found = []
    for path in sorted((config_dir / "projects").glob("*/chats/*.runtime.json")):
        live = read_json(path)
        if not live or live.get("hostname") != host:
            continue
        pid = live.get("pid")
        if not isinstance(pid, int) or not land.alive(pid):
            continue
        sid = str(live.get("session_id") or path.name.removesuffix(".runtime.json"))
        stem = path.name.removesuffix(".runtime.json")
        try:
            fresh = time.time() - path.with_name(stem + ".jsonl").stat().st_mtime < BUSY_SECONDS
        except OSError:
            fresh = False
        title = read_json(path.with_name(stem + ".title.json")) or {}
        found.append(
            {
                "sessionId": sid,
                "id": sid[:8],
                "pid": pid,
                "cwd": str(live.get("work_dir") or ""),
                "kind": "main",
                "name": as_text(title.get("displayName")),
                "startedAt": as_number(live.get("started_at")) * 1000,
                "status": "busy" if fresh else "idle",
            }
        )
    return found


def open_wait(cache: Path, sid: str) -> tuple[float, str] | None:
    """The session's oldest open permission or question wait (waits.py), if any."""
    folder = cache / "claude-board" / "waits" / "open"
    best = None
    for path in folder.glob(f"{sid}.*") if folder.is_dir() else []:
        try:
            start, kind, _root = path.read_text().split(" ", 2)
            start = float(start)
        except (OSError, ValueError):
            continue
        if kind in ("permission", "question") and (best is None or start < best[0]):
            best = (start, kind)
    return best


def iso_seconds(text: str | None) -> float | None:
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return None


def activity(agent: dict, job: dict) -> tuple[str, str]:
    """What the session does: "answer" (it waits for the user), "working" or "idle",
    and a line on it. The background sessions say what they need in their job file."""
    needs = as_text(job.get("needs"))
    detail = as_text(job.get("detail"))
    state = agent.get("state") or job.get("state")
    if agent.get("status") == "waiting":
        return "answer", needs or as_text(agent.get("waitingFor")) or "waiting"
    if agent.get("kind") == "background" and state == "blocked" and needs:
        return "answer", needs
    if agent.get("status") == "busy" or state == "working":
        return "working", detail
    return "idle", detail


def session_row(agent: dict, config_dir: Path) -> dict:
    short = as_text(agent.get("id"))
    live = read_json(config_dir / "sessions" / f"{agent['pid']}.json") if agent.get("pid") else None
    live = live or {}
    job = (read_json(config_dir / "jobs" / short / "state.json") if short else None) or {}
    what, detail = activity(agent, job)
    since = (
        as_number(live.get("statusUpdatedAt")) / 1000
        or iso_seconds(job.get("updatedAt"))
        or as_number(agent.get("startedAt")) / 1000
    )
    key = account_key(config_dir)
    return {
        "id": agent["sessionId"],
        "short": short,
        "account": key,
        "config_dir": str(config_dir),
        "kind": as_text(agent.get("kind")),
        "name": as_text(agent.get("name"))
        or as_text(job.get("name"))
        or short
        or agent["sessionId"][:8],
        "cwd": agent["cwd"],
        "activity": what,
        "detail": detail,
        "since": since,
        "tmux": as_text(live.get("tmux")) or None,
    }


# ---- projects ---------------------------------------------------------------------


def uses_method(root: Path) -> bool:
    return (root / "ROADMAP.md").is_file() and (root / ".agent" / "milestones").is_dir()


def find_root(cwd: str) -> Path:
    """The milestone-flow project a folder is in, else its git root, else the folder.
    A worktree under `<project>/.qwen/worktrees/` (a side track's) belongs to its
    project, though it holds a copy of the project's files."""
    start = Path(cwd)
    for folder in start.parents:
        if folder.name == "worktrees" and folder.parent.name == ".qwen":
            start = folder.parent.parent
            break
    chain = [start, *start.parents]
    for folder in chain:
        if uses_method(folder):
            return folder
    for folder in chain:
        if (folder / ".git").exists():
            return folder
    return start


def is_scratch(root: Path, home: Path, configs: list[Path]) -> bool:
    """A folder of a trial or a test: in the cache, in an account's own folder
    (background sessions keep their scratch work there) or, for a folder outside the
    home, in the temp folder."""
    scratch = [home / ".cache", *configs]
    if home not in root.parents:
        scratch.append(Path(tempfile.gettempdir()))
    return any(folder == root or folder in root.parents for folder in scratch)


def newest(files) -> list[Path]:
    """The most recently changed of the files, as a list of one or none; a file that
    goes away while the others are looked at (Qwen cleans up its transcripts) is skipped."""
    best, latest = [], -1.0
    for path in files:
        try:
            changed = path.stat().st_mtime
        except OSError:
            continue
        if changed > latest:
            best, latest = [path], changed
    return best


def transcript_cwds(config_dir: Path) -> set[str]:
    """The folder each project of the account was last used in: the cwd of the newest
    transcript in each of its project folders."""
    found = set()
    for folder in (config_dir / "projects").glob("*"):
        for path in newest((folder / "chats").glob("*.jsonl")):
            try:
                with path.open(errors="replace") as lines:
                    for _, line in zip(range(CWD_SEARCH_LINES), lines):
                        match = SESSION_CWD.search(line)
                        if match:
                            found.add(match.group(1))
                            break
            except OSError:
                pass
    return found


def section_lines(content: str, heading: str) -> list[tuple[int, str]]:
    """(line number, line) for the lines under "## heading", up to the next heading."""
    inside, found = False, []
    for number, line in enumerate(split_lines(content), 1):
        if line.startswith("## "):
            inside = line[3:].strip() == heading
        elif inside:
            found.append((number, line))
    return found


def reviews(root: Path) -> list[dict]:
    """The reviews in REVIEW.md, newest first as written: open ones and put-off ones. A
    background session writes its gate's review in its worktree, so those count too; a
    worktree branched while REVIEW.md was in the checkout repeats it, and is left out."""
    found = []
    for folder in [root, *sorted((root / ".qwen" / "worktrees").glob("*"))]:
        seen = {r["milestone"] for r in found}
        if folder != root:  # a closed review's copy in a worktree branched earlier is no review
            seen |= {p.name.split("-")[0] for p in (root / ".agent" / "archive").glob("M*")}
        found += [r for r in reviews_in(folder / "REVIEW.md") if r["milestone"] not in seen]
    return found


def reviews_in(path: Path) -> list[dict]:
    try:
        lines = split_lines(read_text(path))
        since = path.stat().st_mtime
    except (OSError, ValueError):
        return []
    found = []
    for number, line in enumerate(lines, 1):
        match = REVIEW_HEADING.match(line)
        if match:
            nearby = lines[number : number + 3]
            found.append(
                {
                    "milestone": match.group(1),
                    "title": match.group(2),
                    "line": number,
                    "put_off": any(n.startswith("Put off") for n in nearby),
                    "since": since,
                    "path": str(path),
                }
            )
    return found


def waiting_lines(root: Path, has_reviews: bool) -> list[dict]:
    """The open lines under Waiting on you in ROADMAP.md. A review's own line is left
    out when REVIEW.md lists it."""
    try:
        content = read_text(root / "ROADMAP.md")
    except (OSError, ValueError):
        return []
    found = []
    for number, line in section_lines(content, "Waiting on you"):
        match = re.match(r"^- \[ \] (.*)$", line)
        if match and not (has_reviews and MIRRORED_REVIEW.match(match.group(1))):
            body = match.group(1)
            found.append({"text": body, "line": number, "blocks": "Qwen waits for it" in body})
    return found


def milestones(root: Path) -> list[dict]:
    found = []
    for path in (root / ".agent" / "milestones").glob("M*.md"):
        try:
            lines = split_lines(read_text(path))
        except OSError:
            continue
        head = MILESTONE_HEADING.match(lines[0]) if lines else None
        status = next(
            (m.group(1) for m in (re.match(r"^Status: (\w+)", ln) for ln in lines) if m), "planned"
        )
        if head:
            found.append(
                {
                    "id": head.group(1),
                    "gate": bool(head.group(2)),
                    "title": head.group(3),
                    "status": status,
                }
            )
    return sorted(found, key=lambda m: int(m["id"][1:]))


def current_milestone(todo: list[dict]) -> dict | None:
    for wanted in ("active", "review"):
        for milestone in todo:
            if milestone["status"] == wanted:
                return milestone
    return next((m for m in todo if m["status"] != "done"), None)


def tracks(root: Path) -> list[dict]:
    """The side tracks of a project: a worktree `.qwen/worktrees/track-<slug>` is
    one until the user takes or drops it; an agent isolation worktree (agent-<id>,
    0.x's naming) counts once it writes TRACK.md. `report` is its TRACK.md, once written."""
    found = []
    folder = root / ".qwen" / "worktrees"
    for worktree in sorted(folder.iterdir() if folder.is_dir() else []):
        report = worktree / "TRACK.md"
        if not worktree.name.startswith("track-") and not report.is_file():
            continue
        found.append(
            {
                "slug": worktree.name.removeprefix("track-"),
                "worktree": str(worktree),
                "report": str(report) if report.is_file() else None,
                "since": report.stat().st_mtime if report.is_file() else None,
            }
        )
    return found


def project_row(root: Path) -> dict:
    todo = milestones(root)
    open_ones = [m for m in todo if m["status"] != "done"]
    done = len(list((root / ".agent" / "archive").glob("M*.md"))) + len(todo) - len(open_ones)
    their_reviews = reviews(root)
    return {
        "name": root.name,
        "path": str(root),
        "current": current_milestone(open_ones),
        "done": done,
        "total": done + len(open_ones),
        "reviews": their_reviews,
        "tracks": tracks(root),
        "ready": land.ready(root) if (root / ".git").exists() else [],
        "waiting": waiting_lines(root, bool(their_reviews)),
    }


# ---- the board --------------------------------------------------------------------


def refusal_of(transcript: Path | None) -> dict | None:
    """The auto mode refusals of a transcript's last turn, or None when there are none."""
    found = refusals.read(transcript) if transcript else None
    return found if found and found["refused"] else None


def session_transcript(session: dict) -> Path | None:
    projects = Path(session["config_dir"]) / "projects"
    return next(projects.glob(f"*/chats/{session['id']}.jsonl"), None)


def long_note(session: dict, now: float) -> dict | None:
    """A main session that has run for days or through many compactions: {"note", "hint"}.
    Background sessions (a track) are not flagged; runners aren't sessions."""
    if session["kind"] == "background":
        return None
    path = session_transcript(session)
    flag = long_sessions.flag(long_sessions.read(path), now) if path else None
    if not flag:
        return None
    parts = [f"{flag['days']}d old"] if flag["days"] >= long_sessions.DAYS else []
    if flag["fresh"]:
        parts.append(f"{flag['compactions']} compactions")
    note = ", ".join(parts)
    hint = "a fresh session is a clean break" if flag["fresh"] else None
    return {"note": note, "hint": hint}


def refusal_rows(sessions: list[dict], runners: list[dict], now: float = 0) -> list[dict]:
    """A session or runner with refused calls in its last turn, for Needs you."""
    rows = []
    for kind, item, path in [("session", s, session_transcript(s)) for s in sessions] + [
        ("runner", r, Path(r["transcript"])) for r in runners
    ]:
        found = refusal_of(path)
        if not found:
            continue
        name = item["name"] if kind == "session" else f"{item['milestone'] or 'runner'} runner"
        n = found["refused"]
        row = {
            "kind": "refused",
            "project": item["project"],
            "title": name,
            "detail": f"auto mode refused {n} call{'s' if n != 1 else ''}"
            + (", stopped" if found["stopped"] else ""),
            "hint": f"restart it as {refusals.HINT}"
            if kind == "session"
            else f"restart the session that started it as {refusals.HINT}",
            "refused": n,
            "stopped": found["stopped"],
            "since": iso_seconds(found["last"]) or now,
            "project_path": item["project_path"],
            "id": item["id"],
        }
        if kind == "session":
            row["session"] = item["id"]
        rows.append(row)
    return sorted(rows, key=lambda r: (not r["stopped"], r["since"]))


def needs_rows(sessions: list[dict], projects: list[dict]) -> list[dict]:
    """What waits for the user, in the order of the action it needs: an answer, a
    review, a Waiting on you line; the longest wait first."""
    rows = []
    for s in sorted((s for s in sessions if s["activity"] == "answer"), key=lambda s: s["since"]):
        rows.append(
            {
                "kind": "answer",
                "project": s["project"],
                "title": s["name"],
                "detail": s["detail"],
                "since": s["since"],
                "session": s["id"],
                "project_path": s["project_path"],
            }
        )
    reviewing = sorted(
        ((p, r) for p in projects for r in p["reviews"]),
        key=lambda pr: (pr[1]["since"], pr[0]["name"]),
    )
    for p, r in reviewing:
        detail = "put off" if r["put_off"] else "review waiting"
        rows.append(
            {
                "kind": "review",
                "project": p["name"],
                "title": f"{r['milestone']} {r['title']}",
                "detail": detail,
                "put_off": r["put_off"],
                "since": r["since"],
                "project_path": p["path"],
                "path": r["path"],
                "line": r["line"],
            }
        )
    for p in projects:
        for r in p.get("ready", []):  # a background session's hand-off: `L` on the board lands it
            rows.append(
                {
                    "kind": "ready",
                    "project": p["name"],
                    "title": f"{r['milestone']} ready to land",
                    "detail": r["subject"],
                    "project_path": p["path"],
                    "path": r["path"],
                    "branch": r["branch"],
                }
            )
    working = {s["cwd"] for s in sessions if s["activity"] == "working"}
    for p in projects:
        for t in p["tracks"]:
            if t["report"] and t["worktree"] not in working:  # finished, or waiting for the user
                rows.append(
                    {
                        "kind": "track",
                        "project": p["name"],
                        "title": f"track {t['slug']}",
                        "detail": "report ready",
                        "since": t["since"],
                        "project_path": p["path"],
                        "path": t["report"],
                    }
                )
    for p in projects:
        for w in p["waiting"]:
            rows.append(
                {
                    "kind": "waiting",
                    "project": p["name"],
                    "title": w["text"],
                    "detail": "Qwen waits for it" if w["blocks"] else "",
                    "project_path": p["path"],
                    "path": f"{p['path']}/ROADMAP.md",
                    "line": w["line"],
                }
            )
    return rows


def collect(home: Path, cache: Path, fake_agents: dict | None, now: float) -> dict:
    configs = accounts(home)
    with ThreadPoolExecutor() as pool:  # each account's scan reads its own sidecars
        listed = list(pool.map(lambda config: list_agents(config, fake_agents), configs))
    sessions = []
    for config, agents in zip(configs, listed):
        for agent in agents:
            if (
                isinstance(agent, dict)
                and as_text(agent.get("sessionId"))
                and as_text(agent.get("cwd"))
            ):
                sessions.append(session_row(agent, config))
    for session in sessions:  # an open permission or question wait: the session asks
        wait = open_wait(cache, session["id"])
        if wait:
            session["activity"], session["detail"], session["since"] = "answer", wait[1], wait[0]

    roots = {}  # path -> root, so that a folder seen twice is one project
    for session in sessions:
        root = find_root(session["cwd"])
        session["project"], session["project_path"] = root.name, str(root)
        if uses_method(root):
            roots[str(root)] = root
    for cwd in {c for config in configs for c in transcript_cwds(config)}:
        root = find_root(cwd)
        if uses_method(root) and not is_scratch(root, home, configs):
            roots[str(root)] = root
    for session in sessions:
        session["long"] = long_note(session, now)
    projects = [project_row(root) for _, root in sorted(roots.items(), key=lambda kv: kv[1].name)]

    runners = runner_status.collect(home, cache, now)
    needs = needs_rows(sessions, projects)
    asking = {r["session"] for r in needs if r["kind"] == "answer"}  # one row per session
    refused = [r for r in refusal_rows(sessions, runners, now) if r.get("session") not in asking]
    needs[:0] = refused  # a stopped agent first: it does nothing until you restart it
    return {
        "now": now,
        "accounts": [
            {
                "key": account_key(c),
                "label": account_label(account_key(c)),
                **usage(cache, account_key(c)),
            }
            for c in configs
        ],
        "needs": needs,
        "sessions": sessions,
        "runners": runners,
        "machine": machine_lock.collect(),
        "projects": projects,
        "counts": {
            "answer": sum(r["kind"] == "answer" for r in needs),
            "review": sum(r["kind"] == "review" for r in needs),
            "track": sum(r["kind"] == "track" for r in needs),
            "ready": sum(r["kind"] == "ready" for r in needs),
            "waiting": sum(r["kind"] == "waiting" for r in needs),
            "refused": len(refused),
            "working": sum(s["activity"] == "working" for s in sessions),
            "sessions": len(sessions),
            "runners": len(runners),
        },
    }


# ---- a preview of a session -------------------------------------------------------


def message_text(entry: dict) -> str:
    """The words of one transcript entry: its text, and the tools it calls."""
    message = entry.get("message")
    parts = message.get("parts") if isinstance(message, dict) else None
    out = []
    for part in parts if isinstance(parts, list) else []:
        if not isinstance(part, dict):
            continue
        if "text" in part and not part.get("thought"):
            out.append(as_text(part.get("text")))
        elif isinstance(part.get("functionCall"), dict):
            call = part["functionCall"]
            args = call.get("args")
            args = args if isinstance(args, dict) else {}
            what = args.get("command") or args.get("file_path") or args.get("description") or ""
            out.append(f"[{call.get('name')}] {what}")
        elif isinstance(part.get("functionResponse"), dict):
            resp = part["functionResponse"].get("response")
            text = resp.get("output") if isinstance(resp, dict) else resp
            if isinstance(text, str) and text.strip():
                out.append(text)
    return "\n".join(out)


def tail(home: Path, session_id: str) -> str:
    """The last messages of a session, one block per message."""
    for config in accounts(home):
        for path in (config / "projects").glob(f"*/chats/{session_id}.jsonl"):
            try:
                with path.open("rb") as f:
                    f.seek(0, os.SEEK_END)
                    start = max(0, f.tell() - TAIL_BYTES)
                    f.seek(start)
                    lines = f.read().decode(errors="replace").split("\n")
            except OSError:  # Qwen cleaned the transcript up meanwhile
                continue
            if start:
                lines = lines[1:]  # cut in the middle
            shown = []
            for line in lines:
                try:
                    entry = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if not isinstance(entry, dict):
                    continue
                text = (
                    message_text(entry).strip()
                    if entry.get("type") in ("user", "assistant", "tool_result")
                    else ""
                )
                if text and entry.get("provenance") != "system":
                    who = "you" if entry["type"] == "user" else "qwen"
                    flat = " ".join(text.split())
                    shown.append(f"{who}: {flat[:TAIL_WIDTH]}")
            return "\n\n".join(shown[-TAIL_MESSAGES:])
    return ""


def emit(text: str) -> None:
    """Print text; a lone surrogate (a JSON "\\ud800" escape) can't be written as UTF-8
    and becomes "?"."""
    sys.stdout.write(text.encode("utf-8", "replace").decode("utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument("--json", action="store_true")
    what.add_argument("--tail", metavar="SESSION_ID")
    parser.add_argument("--home", type=Path, default=Path.home())
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--agents-json", type=Path)
    parser.add_argument("--now", type=float, default=None)
    args = parser.parse_args()

    if args.tail:
        emit(tail(args.home, args.tail) + "\n")
        return 0
    cache = args.cache or Path(os.environ.get("XDG_CACHE_HOME") or args.home / ".cache")
    fake = json.loads(args.agents_json.read_text()) if args.agents_json else None
    now = args.now if args.now is not None else time.time()
    emit(json.dumps(collect(args.home, cache, fake, now), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
