"""What a milestone runner pays before its first useful step, from Qwen Code's transcripts.

Input: a project folder, the account folder's `projects/` (default `~/.qwen/projects`).
Output: runners(...) -> one dict per runner of the project: `start` (the first call's
whole input: system prompt, tools, AGENTS.md files, the task), `peak` (the largest input
of any call), and `read`, the tokens it took in before its first edit, by kind: skills
(skill texts injected as tool results), decisions, milestone, flow (roadmap, inbox,
review), agents (AGENTS.md files), code (everything else). render(rows) -> a table with
a median row.

A runner is a subagent transcript, `projects/<project>/subagents/<session>/agent-*.jsonl`,
whose `.meta.json` names the agent type `runner`. Tokens are characters / 4.
Reads only the transcripts.
"""

import json
import re
import statistics
import sys
from pathlib import Path

KINDS = ("skills", "decisions", "milestone", "flow", "agents", "code")
EDITS = ("Edit", "Write", "NotebookEdit", "edit", "write_file", "notebook_edit")
PATTERNS = (  # first match wins; applied to the tool call's path or command
    ("agents", re.compile(r"(^|[/\s])AGENTS\.md")),
    ("decisions", re.compile(r"\.agent/decisions\.md")),
    ("milestone", re.compile(r"\.agent/milestones")),
    ("flow", re.compile(r"(^|[/\s])(ROADMAP|INBOX|REVIEW)\.md|\.agent/")),
)
BOOKKEEPING = ("decisions", "milestone", "flow")  # the runner's own edits at Start
SKILL = re.compile(r"Base directory for this skill: \S+/skills/(\S+)")


def kind_of(call_input) -> str:
    if isinstance(call_input, dict):
        text = str(call_input.get("file_path") or call_input.get("path") or call_input.get("command") or call_input)
    else:
        text = str(call_input)
    return next((kind for kind, pattern in PATTERNS if pattern.search(text)), "code")


def text_of(content) -> str:
    if isinstance(content, list):
        return "".join(b.get("text", "") for b in content if isinstance(b, dict))
    return content if isinstance(content, str) else ""


def context_of(usage: dict) -> int:
    return int(usage.get("promptTokenCount") or 0)


def runner_start(path: Path) -> dict:
    """`start`, `peak` and `read` of one runner transcript."""
    start = peak = 0
    read = dict.fromkeys(KINDS, 0)
    calls = {}  # tool_use id -> kind, for calls before the first edit
    edited = False  # a code or AGENTS.md edit; Start's edits of the flow files don't count
    for line in path.read_text(errors="replace").splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict):
            continue
        message = entry.get("message")
        if not isinstance(message, dict):
            continue
        parts = message.get("parts") or []
        if entry.get("type") == "assistant":
            usage = entry.get("usageMetadata")
            if isinstance(usage, dict) and context_of(usage):
                start = start or context_of(usage)
                peak = max(peak, context_of(usage))
            for part in parts:
                if isinstance(part, dict) and isinstance(part.get("functionCall"), dict):
                    call = part["functionCall"]
                    kind = kind_of(call.get("args"))
                    if call.get("name") in EDITS and kind not in BOOKKEEPING:
                        edited = True
                    if not edited:
                        calls[call.get("id")] = kind
        elif entry.get("type") == "tool_result":
            for part in parts:
                if not isinstance(part, dict) or not isinstance(part.get("functionResponse"), dict):
                    continue
                resp = part["functionResponse"]
                kind = calls.get(resp.get("id"))
                body = resp.get("response")
                text = str(body.get("output") or "") if isinstance(body, dict) else str(body or "")
                if kind:
                    read[kind] += len(text) // 4
                if not edited and SKILL.search(text):
                    read["skills"] += len(text) // 4
        elif entry.get("type") == "user" and not edited:
            for part in parts:
                text = part.get("text", "") if isinstance(part, dict) else ""
                if SKILL.search(text):
                    read["skills"] += len(text) // 4
    return {"start": start, "peak": peak, "read": read}


def is_runner(meta: Path) -> bool:
    try:
        return str(json.loads(meta.read_text()).get("agentType", "")).endswith("runner")
    except (OSError, ValueError, AttributeError):
        return False


def slug(project: Path) -> str:
    return re.sub(r"[^A-Za-z0-9]", "-", str(project.resolve()))


def runners(project: Path, projects_dirs: list[Path]) -> list[dict]:
    """The runners of `project`, in the order of their transcripts' paths."""
    rows = []
    seen = set()  # the accounts may share one folder
    for folder in projects_dirs:
        for transcript in sorted((folder / slug(project)).glob("subagents/*/agent-*.jsonl")):
            if transcript.resolve() in seen:
                continue
            seen.add(transcript.resolve())
            if is_runner(transcript.with_suffix(".meta.json")):
                row = runner_start(transcript)
                if row["start"]:
                    rows.append({"id": transcript.stem[6:14], **row})
    return rows


def render(rows: list[dict]) -> str:
    if not rows:
        return "no runner transcripts found"
    head = ["runner", "start", *KINDS, "peak"]
    table = [head]
    columns = [[r["start"]] + [r["read"][k] for k in KINDS] + [r["peak"]] for r in rows]
    for row, cols in zip(rows, columns):
        table.append([row["id"], *map(str, cols)])
    medians = [str(round(statistics.median(c))) for c in zip(*columns)]
    table.append(["median", *medians])
    widths = [max(len(r[i]) for r in table) for i in range(len(head))]
    lines = ["  ".join(c.rjust(w) if i else c.ljust(w) for i, (c, w) in enumerate(zip(r, widths))) for r in table]
    lines.insert(1, "  ".join("-" * w for w in widths))
    lines.insert(-1, lines[1])
    return f"{len(rows)} runners, tokens (read = before the first edit)\n" + "\n".join(lines)


def main(argv: list[str]) -> None:
    project = Path(argv[0] if argv else ".")
    accounts = [Path.home() / ".qwen" / "projects"]
    print(render(runners(project, accounts)))


if __name__ == "__main__":
    main(sys.argv[1:])
