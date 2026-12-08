"""What a milestone runner pays before its first useful step, from Claude Code's transcripts.

Input: a project folder, the account folders' `projects/` (default `~/.claude*/projects`).
Output: runners(...) -> one dict per runner of the project: `start` (the first call's
whole input: system prompt, tools, CLAUDE.md files, the task), `peak` (the largest input
of any call), and `read`, the tokens it took in before its first edit, by kind: skills
(skill texts injected as user messages), decisions, milestone, flow (roadmap, inbox,
review), claude (CLAUDE.md files), code (everything else). render(rows) -> a table with
a median row.

A runner is a subagent transcript, `<session>/subagents/agent-*.jsonl`, whose
`.meta.json` names the agent type `milestone-flow:runner`. Tokens are characters / 4.
Reads only the transcripts.
"""

import json
import re
import statistics
import sys
from pathlib import Path

KINDS = ("skills", "decisions", "milestone", "flow", "claude", "code")
EDITS = ("Edit", "Write", "NotebookEdit")
PATTERNS = (  # first match wins; applied to the tool call's path or command
    ("claude", re.compile(r"(^|[/\s])CLAUDE\.md")),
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
    return sum(
        int(usage.get(k) or 0)
        for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
    )


def runner_start(path: Path) -> dict:
    """`start`, `peak` and `read` of one runner transcript."""
    start = peak = 0
    read = dict.fromkeys(KINDS, 0)
    calls = {}  # tool_use id -> kind, for calls before the first edit
    edited = False  # a code or CLAUDE.md edit; Start's edits of the flow files don't count
    for line in path.read_text(errors="replace").splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict):
            continue
        attachment = entry.get("attachment")
        if isinstance(attachment, dict) and attachment.get("type") == "nested_memory" and not edited:
            content = attachment.get("content")
            read["claude"] += len(text_of(content.get("content") if isinstance(content, dict) else "")) // 4
            continue
        message = entry.get("message")
        if not isinstance(message, dict):
            continue
        if entry.get("type") == "assistant":
            usage = message.get("usage")
            if isinstance(usage, dict) and context_of(usage):
                start = start or context_of(usage)
                peak = max(peak, context_of(usage))
            for block in message.get("content") or []:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    kind = kind_of(block.get("input"))
                    if block.get("name") in EDITS and kind not in BOOKKEEPING:
                        edited = True
                    if not edited:
                        calls[block["id"]] = kind
        elif entry.get("type") == "user":
            content = message.get("content")
            for block in [content] if isinstance(content, str) else content or []:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    kind = calls.get(block.get("tool_use_id"))
                    if kind:
                        read[kind] += len(text_of(block.get("content"))) // 4
                elif not edited:
                    text = block.get("text", "") if isinstance(block, dict) else block
                    if SKILL.search(text):
                        read["skills"] += len(text) // 4
    return {"start": start, "peak": peak, "read": read}


def is_runner(meta: Path) -> bool:
    try:
        return json.loads(meta.read_text()).get("agentType") == "milestone-flow:runner"
    except (OSError, ValueError, AttributeError):
        return False


def slug(project: Path) -> str:
    return re.sub(r"[^A-Za-z0-9]", "-", str(project.resolve()))


def runners(project: Path, projects_dirs: list[Path]) -> list[dict]:
    """The runners of `project`, in the order of their transcripts' paths."""
    rows = []
    seen = set()  # the accounts may share one folder
    for folder in projects_dirs:
        for transcript in sorted((folder / slug(project)).glob("*/subagents/agent-*.jsonl")):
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
    accounts = sorted(Path.home().glob(".claude*/projects"))
    print(render(runners(project, accounts)))


if __name__ == "__main__":
    main(sys.argv[1:])
