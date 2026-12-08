#!/usr/bin/env python3
"""PostToolUse hook for the LSP tool: catch the first project-wide lookup per server.

A language server answers its first request before it has loaded the project, so
the first findReferences (or call hierarchy, implementation or workspace symbol
lookup) can quietly miss every file but the open one. basedpyright catches up within
a couple of seconds; vtsls on a big TypeScript project took 16 to 27 seconds in the
trial, depending on the machine's load. So the first time each server answers such a
lookup, this hook waits until that server stops using CPU (at most MAX_WAIT_S; a
fixed FALLBACK_WAIT_S where it can't watch processes) and tells Claude to repeat it.

Input: the hook's JSON on stdin. Output: a PostToolUse additionalContext note, or
nothing. State: one small file per Claude Code process (servers live as long as it
does) in $CLAUDE_PLUGIN_DATA, or the temp dir.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable

PROJECT_WIDE = {"findReferences", "goToImplementation", "incomingCalls", "workspaceSymbol"}
MAX_WAIT_S = 60
FALLBACK_WAIT_S = 20
HOOK_TIMEOUT_S = 90  # hooks.json; a wait must end well before it
IDLE_SHARE = 0.1  # of one core: below this, a server counts as idle
STALE_AFTER_S = 7 * 24 * 3600
PLUGIN_ROOT = Path(os.environ.get("CLAUDE_PLUGIN_ROOT") or Path(__file__).resolve().parents[1])
NOTE = (
    "mason-lsp: this was the first project-wide {op} since the {server} language server "
    "started. It may still have been loading the project, so the result can miss uses in "
    "files other than the open one. This hook waited {s} seconds for it to finish "
    "loading. Repeat the call before relying on it."
)


# --- Which server, and whether this lookup is its first.

def servers_by_extension(lsp_json: Path) -> dict[str, tuple[str, str]]:
    """File extension -> (server name, server binary) from the plugin's .lsp.json."""
    found = {}
    for name, cfg in json.loads(lsp_json.read_text()).items():
        binary = Path((cfg.get("args") or [cfg["command"]])[0]).name
        for ext in cfg.get("extensionToLanguage", {}):
            found[ext] = (name, binary)
    return found


def lookup(event: dict, servers: dict[str, tuple[str, str]]) -> tuple[str, str, str] | None:
    """(operation, server, binary) for a successful project-wide LSP lookup, else None."""
    tool_input = event.get("tool_input") or {}
    op = tool_input.get("operation")
    response = event.get("tool_response")
    if event.get("tool_name") != "LSP" or op not in PROJECT_WIDE:
        return None
    if not isinstance(response, dict) or not isinstance(response.get("fileCount"), int):
        return None  # an error, such as a server that couldn't start: nothing to wait for
    server = servers.get(Path(tool_input.get("filePath") or "").suffix)
    return (op, *server) if server else None


def state_file(seen_dir: Path, owner: str) -> Path:
    return seen_dir / "".join(c for c in owner if c.isalnum() or c in "-_")


def seen(path: Path) -> set[str]:
    try:
        return set(path.read_text().splitlines())
    except OSError:  # none yet, or a folder it can't read
        return set()


def remember(path: Path, server: str) -> bool:
    """Note the server as seen; False when the state folder can't be written (then
    the next lookup gets the note again, which is better than failing the hook)."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as f:
            f.write(server + "\n")
        return True
    except OSError:
        return False


def prune(seen_dir: Path, now: float) -> None:
    """Drop state older than a week."""
    try:
        files = list(seen_dir.glob("*"))
    except OSError:
        return
    for f in files:
        try:
            if now - f.stat().st_mtime > STALE_AFTER_S:
                f.unlink()
        except OSError:
            pass


# --- Watching the server's processes, from /proc (Linux).

def _stat(pid: int) -> list[str] | None:
    """/proc/<pid>/stat fields from the 3rd on: [1] ppid, [11] utime, [12] stime,
    [19] start time."""
    try:
        text = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return None
    return text[text.rfind(")") + 2:].split()


def _cmdline(pid: int) -> list[str]:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return []
    return [a.decode(errors="replace") for a in raw.split(b"\0") if a]


def is_claude(argv: list[str]) -> bool:
    return bool(argv) and (Path(argv[0]).name == "claude"
                           or any("claude-code" in a for a in argv[1:4]))


def session_pid() -> int | None:
    """The Claude Code process: the nearest ancestor that is the claude binary."""
    pid = os.getppid()
    for _ in range(5):
        if pid <= 1:
            return None
        if is_claude(_cmdline(pid)):
            return pid
        fields = _stat(pid)
        pid = int(fields[1]) if fields else 0
    return None


def owner_key(event: dict, claude: int | None) -> str:
    """Servers live as long as the Claude Code process, so key the state on it (its
    pid and start time); fall back to the session id where /proc isn't there."""
    fields = _stat(claude) if claude else None
    if fields:
        return f"pid{claude}-{fields[19]}"
    return f"session-{event.get('session_id') or 'none'}"


def _children() -> dict[int, list[int]]:
    found: dict[int, list[int]] = {}
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit():
            fields = _stat(int(entry.name))
            if fields:
                found.setdefault(int(fields[1]), []).append(int(entry.name))
    return found


def server_pids(claude: int, binary: str) -> list[int]:
    """The server's processes under Claude Code: those running `binary`, and their
    children (vtsls runs tsserver in child processes)."""
    children = _children()
    found, todo = [], [(p, False) for p in children.get(claude, [])]
    while todo:
        pid, inside = todo.pop()
        inside = inside or any(Path(a).name == binary for a in _cmdline(pid)[:3])
        if inside:
            found.append(pid)
        todo += [(c, inside) for c in children.get(pid, [])]
    return found


def cpu_ticks(pids: list[int]) -> dict[int, int]:
    ticks = {}
    for pid in pids:
        fields = _stat(pid)
        if fields:
            ticks[pid] = int(fields[11]) + int(fields[12])
    return ticks


def wait_until_idle(ticks: Callable[[], dict[int, int]], sleep: Callable[[float], None],
                    clock: Callable[[], float], hz: float, max_wait: float,
                    interval: float = 1.0) -> float:
    """Sleep until two readings in a row show the processes below IDLE_SHARE of a
    core, or max_wait passes. A process that appears counts all its CPU time; one
    that exits counts nothing. Returns the seconds waited."""
    start = clock()
    quiet = 0
    before = ticks()
    while clock() - start < max_wait:
        sleep(interval)
        now = ticks()
        used = sum(max(0, t - before.get(pid, 0)) for pid, t in now.items())
        quiet = quiet + 1 if used < IDLE_SHARE * hz * interval else 0
        before = now
        if quiet >= 2:
            break
    return clock() - start


def max_wait() -> float:
    try:
        wanted = float(os.environ.get("MASON_LSP_MAX_WAIT", MAX_WAIT_S))
    except ValueError:
        wanted = MAX_WAIT_S
    return min(max(wanted, 0.0), HOOK_TIMEOUT_S - 10)


def wait_for(claude: int | None, binary: str) -> float:
    limit = max_wait()
    if claude is None or not server_pids(claude, binary):
        wait = min(FALLBACK_WAIT_S, limit)
        time.sleep(wait)
        return wait
    hz = os.sysconf("SC_CLK_TCK")
    return wait_until_idle(lambda: cpu_ticks(server_pids(claude, binary)), time.sleep,
                           time.monotonic, hz, limit)


def main() -> None:
    try:
        event = json.load(sys.stdin)
    except json.JSONDecodeError:
        return
    try:
        servers = servers_by_extension(PLUGIN_ROOT / ".lsp.json")
    except (OSError, ValueError, KeyError):
        return
    found = lookup(event, servers)
    if not found:
        return
    op, server, binary = found
    claude = session_pid()
    seen_dir = Path(os.environ.get("CLAUDE_PLUGIN_DATA") or tempfile.gettempdir()) / "mason-lsp-first-lookup"
    state = state_file(seen_dir, owner_key(event, claude))
    if server in seen(state):
        return
    waited = wait_for(claude, binary)
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PostToolUse",
        "additionalContext": NOTE.format(op=op, server=server, s=round(waited)),
    }}), flush=True)
    remember(state, server)  # after the note: if the hook is killed, the next lookup retries
    prune(seen_dir, time.time())


if __name__ == "__main__":
    main()
