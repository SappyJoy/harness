"""Every Qwen Code session on the machine, for the control board's session search.

Input: the account folder's `projects/*/chats/<id>.jsonl` transcripts (each file counts
once), their `<id>.title.json` sidecars (the session's display name), a cache folder.
Output: `sessions.py --index` prints JSON, newest first:
  [{"id", "title", "project", "cwd", "config_dir", "first_prompt", "last_ts", "text"}]
where `text` is a Markdown copy of the conversation in the cache folder, for grep and
a preview: a `# ❯ You · <time>` heading over each prompt, `# ● Qwen` over each reply,
and one dim `*⚙ run_shell_command ×2 · read_file*` line where tools ran (not their input
or output).

Left out: subagent transcripts (the projects' subagents/ folders), trial and job runs
(~/.cache/milestone-flow, a config folder's jobs/, Qwen's scratchpads /tmp/claude-*,
/tmp/plugin-cost-*), sessions with no prompt.

Each transcript is read once: the index keeps its size and offset, and the text copy
grows by what was appended. Reads the transcripts; writes only the cache folder.

  sessions.py --index [--home DIR] [--cache DIR]
"""

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tokens import epoch, prompt_text  # noqa: E402

PROMPT_WIDTH = 200
INDEX_NAME = "index.json"
MARKER = "/.qwen/worktrees/"
FORMAT = 3  # of the text copy: a copy in another format is written again


def accounts(home: Path) -> list[Path]:
    """The Qwen Code 0.x account: ~/.qwen. (~/.qwen-preview is another product with
    another transcript shape, not an account of this one.)"""
    return [d for d in [home / ".qwen"] if d.is_dir()]


def skipped(cwd: str, home: Path) -> bool:
    folders = [home / ".cache" / "milestone-flow"]
    folders += [d / "jobs" for d in home.glob(".qwen*") if d.is_dir()]
    if any(cwd == str(f) or cwd.startswith(str(f) + "/") for f in folders):
        return True
    return cwd.startswith(("/tmp/claude-", "/tmp/plugin-cost-"))


def project_name(cwd: str) -> str:
    return Path(cwd.split(MARKER)[0]).name or cwd


def message_parts(entry: dict) -> list[tuple[str, str]]:
    """What one transcript entry adds to the copy: ("You" | "Qwen", text) or ("tool", name)."""
    kind = entry.get("type")
    if kind not in ("user", "assistant"):
        return []
    message = entry.get("message") or {}
    blocks = message.get("parts") if isinstance(message, dict) else None
    if kind == "user":
        if entry.get("provenance") not in (None, "real_user"):
            return []
        content = "\n".join(b.get("text", "") for b in blocks if isinstance(b, dict) and "text" in b) if isinstance(blocks, list) else None
        if not isinstance(content, str) or not content.strip() or content.lstrip().startswith("<"):
            return []
        return [("You", content)]
    parts = []
    for block in blocks if isinstance(blocks, list) else []:
        if not isinstance(block, dict):
            continue
        if "text" in block and not block.get("thought") and str(block.get("text", "")).strip():
            parts.append(("Qwen", block["text"]))
        elif "functionCall" in block and isinstance(block["functionCall"], dict):
            parts.append(("tool", block["functionCall"].get("name", "tool")))
    return parts


def tool_line(names: list[str]) -> list[str]:
    """One dim line for tools run back to back: `*⚙ Bash ×2 · Read*`."""
    runs = []
    for name in names:
        if runs and runs[-1][0] == name:
            runs[-1][1] += 1
        else:
            runs.append([name, 1])
    return ["*⚙ " + " · ".join(n + (f" ×{k}" if k > 1 else "") for n, k in runs) + "*", ""] if runs else []


def markdown(parts: list[tuple[str, str, float | None]], state: dict) -> list[str]:
    """The copy's lines for (who, text, time) parts: a heading over each prompt and one
    over each reply with its tool runs (`state["who"]` keeps the speaker across runs)."""
    lines, tools = [], []
    for who, text, ts in parts:
        if who != "tool":
            lines += tool_line(tools)
            tools = []
        if who == "You":
            when = time.strftime(" · %Y-%m-%d %H:%M", time.localtime(ts)) if ts else ""
            lines += [f"# ❯ You{when}", ""]
            state["who"] = "You"
        elif state.get("who") != "Qwen":
            lines += ["# ● Qwen", ""]
            state["who"] = "Qwen"
        if who == "tool":
            tools.append(text)
        else:
            lines += [r.rstrip() for r in text.strip().split("\n")] + [""]
    return lines + tool_line(tools)


def read_new(path: Path, state: dict, text_path: Path, home: Path) -> dict:
    """The transcript's state after reading what was appended since `state`; the new
    text goes to the end of `text_path`."""
    size = path.stat().st_size
    if state.get("size", 0) > size or state.get("format") != FORMAT:  # replaced: start over
        state = {"format": FORMAT, "offset": 0, "cwd": None, "prompt": "", "first": None, "last": None}
        text_path.unlink(missing_ok=True)
    state["size"] = size
    if state.get("skip"):
        return state
    with path.open("rb") as f:
        f.seek(state["offset"])
        data = f.read(size - state["offset"])
    end = data.rfind(b"\n") + 1  # a half-written last line waits for the next run
    state["offset"] += end
    parts = []
    for raw in data[:end].decode(errors="replace").split("\n"):
        try:
            entry = json.loads(raw)
        except (ValueError, RecursionError):
            continue
        if not isinstance(entry, dict):
            continue
        if state["cwd"] is None and isinstance(entry.get("cwd"), str):
            state["cwd"] = entry["cwd"]
            if skipped(state["cwd"], home):
                state["skip"] = True
                state["offset"] = size
                break
        found = message_parts(entry)
        if not found:
            continue
        ts = epoch(entry.get("timestamp"))
        if ts is not None:
            state["first"] = state["first"] or ts
            state["last"] = ts
        if not state["prompt"]:
            state["prompt"] = prompt_text(entry)[:PROMPT_WIDTH]
        parts += [(who, text, ts) for who, text in found]
    out = markdown(parts, state)
    if out:
        with text_path.open("a") as f:
            f.write("\n".join(out) + "\n")
    return state


def title_of(path: Path, fallback: str) -> str:
    """The session's display name from its .title.json sidecar, else the first prompt."""
    try:
        name = json.loads(path.with_suffix(".title.json").read_text(errors="replace")).get("displayName")
        return name if isinstance(name, str) and name.strip() else fallback
    except (OSError, ValueError, AttributeError):
        return fallback


def transcripts(home: Path):
    seen = set()
    for config in accounts(home):
        for path in (config / "projects").glob("*/chats/*.jsonl"):
            try:
                real = path.resolve()
            except OSError:
                continue
            if real not in seen:
                seen.add(real)
                yield config, path


def sessions(home: Path, cache: Path) -> list[dict]:
    try:
        files = json.loads((cache / INDEX_NAME).read_text())
    except (OSError, ValueError):
        files = {}
    (cache / "text").mkdir(parents=True, exist_ok=True)
    found, kept = [], {}
    for config, path in transcripts(home):
        sid = path.stem
        text_path = cache / "text" / f"{sid}.txt"
        try:
            state = read_new(path, files.get(sid, {}), text_path, home)
        except OSError:  # gone meanwhile
            continue
        kept[sid] = state
        if state.get("skip") or not state["prompt"]:
            continue
        found.append(
            {
                "id": sid,
                "title": title_of(path, state["prompt"]),
                "project": project_name(state["cwd"] or ""),
                "cwd": state["cwd"],
                "config_dir": str(config),
                "first_prompt": state["prompt"],
                "last_ts": state["last"] or state["first"] or path.stat().st_mtime,
                "text": str(text_path),
            }
        )
    save(cache, kept)
    return sorted(found, key=lambda s: -s["last_ts"])


def save(cache: Path, data: dict) -> None:
    fd, tmp = tempfile.mkstemp(dir=cache, prefix=INDEX_NAME)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
    os.replace(tmp, cache / INDEX_NAME)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--index", action="store_true", required=True)
    parser.add_argument("--home", type=Path, default=Path.home())
    parser.add_argument("--cache", type=Path)
    args = parser.parse_args()
    cache = args.cache or args.home / ".cache" / "claude-board" / "sessions"
    json.dump(sessions(args.home, cache), sys.stdout)


if __name__ == "__main__":
    main()
