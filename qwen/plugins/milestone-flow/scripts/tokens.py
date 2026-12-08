"""Tokens from Qwen Code's transcripts, per project and day, for the board's Week.

Input: the account folders (their `projects/*/chats/*.jsonl` and
`projects/*/subagents/**/*.jsonl`), a cache folder, now.
Output: messages(...) -> [{"project", "ts", "tokens", "cache_read", "prompt"}], one per
API call of the last WEEK_DAYS + 1 days, deduplicated by entry uuid (a forked session
replays old calls), subagents' calls included.

A call's tokens are the input without the cache reads plus the output; cache reads are
counted apart, as they cost a tenth and would bury the rest. Qwen Code writes the usage
on the assistant entry (`usageMetadata`: promptTokenCount includes the cached part,
candidatesTokenCount includes thoughts). A call is charged to the prompt the user
typed last in its file; calls in a subagent's transcript have no prompt of their own.

Each transcript is read once: the cache keeps, per file, the size and offset read so far
and the calls found, so a later run reads only what was appended. Reads only the
transcripts; writes only its cache file.
"""

import json
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path

KEEP_DAYS = 9  # the cache keeps calls this young; the board shows seven days
CWD_LINES = 40
PROMPT_WIDTH = 100
CACHE_NAME = "tokens.json"
CWD = re.compile(r'"cwd":\s*"([^"]+)"')


def epoch(stamp) -> float | None:
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return None


def prompt_text(entry: dict) -> str:
    """What the user typed in a user entry, or "" for Qwen's own notices
    (`<command-name>…`, `<task-notification>…`) and injected context."""
    if entry.get("provenance") not in (None, "real_user"):
        return ""
    message = entry.get("message")
    parts = message.get("parts") if isinstance(message, dict) else None
    content = "".join(
        p.get("text", "") for p in parts if isinstance(p, dict) and "text" in p
    ) if isinstance(parts, list) else None
    if not isinstance(content, str) or content.lstrip().startswith("<"):
        return ""
    return " ".join(content.split())[:PROMPT_WIDTH]


def read_new(path: Path, state: dict) -> dict:
    """The file's state after reading what was appended since `state`."""
    try:
        size = path.stat().st_size
    except OSError:
        return state
    if state.get("size", 0) > size or "offset" not in state:  # replaced: start over
        state = {"offset": 0, "cwd": None, "prompt": None, "calls": {}, "prompts": {}}
    state["size"] = size
    with path.open("rb") as f:
        f.seek(state["offset"])
        data = f.read(size - state["offset"])
    end = data.rfind(b"\n") + 1  # a half-written last line waits for the next run
    state["offset"] += end
    for raw in data[:end].decode(errors="replace").split("\n"):
        if '"usageMetadata"' not in raw and '"type":"user"' not in raw:
            continue
        if state["cwd"] is None:
            match = CWD.search(raw)
            state["cwd"] = match.group(1) if match else None
        try:
            entry = json.loads(raw)
        except (ValueError, RecursionError):
            continue
        if not isinstance(entry, dict):
            continue
        ts = epoch(entry.get("timestamp"))
        if ts is None:
            continue
        if entry.get("type") == "user":
            text = prompt_text(entry)
            if text:
                state["prompt"] = str(ts)
                state["prompts"][state["prompt"]] = text
        elif entry.get("type") == "assistant" and isinstance(entry.get("usageMetadata"), dict):
            usage = entry["usageMetadata"]
            key = entry.get("uuid")
            if not isinstance(key, str):
                continue
            try:
                prompt = int(usage.get("promptTokenCount") or 0)
                cached = int(usage.get("cachedContentTokenCount") or 0)
                out = int(usage.get("candidatesTokenCount") or 0)
            except (TypeError, ValueError):
                continue  # one odd line must not hide the file's other calls
            call = [ts, max(0, prompt - cached), 0, out, cached, state["prompt"]]
            if key not in state["calls"] or call[3] >= state["calls"][key][3]:
                state["calls"][key] = call
    return state


def prune(state: dict, oldest: float) -> None:
    state["calls"] = {k: c for k, c in state["calls"].items() if c[0] >= oldest}
    used = {c[5] for c in state["calls"].values()}
    state["prompts"] = {k: t for k, t in state["prompts"].items() if k in used}


def load(cache: Path) -> dict:
    try:
        data = json.loads((cache / CACHE_NAME).read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save(cache: Path, data: dict) -> None:
    cache.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=cache, prefix=CACHE_NAME)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
    os.replace(tmp, cache / CACHE_NAME)


def transcripts(projects_dirs: list[Path], oldest: float):
    """Every transcript changed since `oldest`, once (the accounts may share one folder)."""
    seen = set()
    for folder in projects_dirs:
        for path in list(folder.glob("*/chats/*.jsonl")) + list(folder.glob("*/subagents/**/*.jsonl")):
            try:
                real = path.resolve()
                if real in seen or path.stat().st_mtime < oldest:
                    continue
            except OSError:
                continue
            seen.add(real)
            yield path


def messages(projects_dirs: list[Path], cache: Path, now: float, project_of) -> list[dict]:
    """The calls of the last KEEP_DAYS days. `project_of(cwd)` names the project of a
    folder."""
    oldest = now - KEEP_DAYS * 86400
    files = load(cache)
    found = {}
    for path in transcripts(projects_dirs, oldest):
        name = str(path)
        try:
            state = read_new(path, files.get(name, {}))
        except OSError:  # Qwen cleaned it up meanwhile
            continue
        prune(state, oldest)
        files[name] = state
        project = project_of(state["cwd"] or "")
        subagent = "subagents" in path.parts
        for key, (ts, plain, created, out, read, prompt) in state["calls"].items():
            old = found.get(key)
            if old is None or out >= old["out"]:
                found[key] = {
                    "project": project,
                    "ts": ts,
                    "tokens": plain + created + out,
                    "out": out,
                    "cache_read": read,
                    "prompt": None if subagent or prompt is None else state["prompts"].get(prompt),
                    "prompt_key": None if subagent or prompt is None else f"{name}:{prompt}",
                }
    save(cache, {k: v for k, v in files.items() if Path(k).exists()})
    return list(found.values())
