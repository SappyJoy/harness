#!/usr/bin/env python3
"""PreToolUse (SubagentHandback) and SubagentStop hook for the gate's evaluator: no `pass`
without a command it ran.

Acts only on a `milestone-flow:evaluator` subagent: the message of its SubagentHandback call,
denied before it is delivered, or the last text of an evaluator that ended without one, blocked at
its stop (`handback.py` says why). A report with no result table (no header row with a Verdict
column) is refused, and the reply says to hand back the table. A row whose
Verdict is `pass` must name, in its Command cell, a command the evaluator ran (a Bash call of
its transcript) or a file it read (a Read, Grep or Glob path). Otherwise the report is refused
and the reply names the rows. `fail` and `not checked` rows pass through, and so does a subagent that isn't the evaluator and
a transcript that can't be found.

An evaluator whose task (the first line of its transcript) starts with "Plan", or says "Plan
checks for M<n>", is the planning
pass at a gate's Start: nothing is built yet, so its report is a table with a Planned check
column, and that is all it is held to. A report with a Verdict column is checked as a gate report
whatever the task says.

A command matches a piece of one the evaluator ran (split at `&&`, `;`, `|`, a background `&`,
newlines, a subshell's parentheses dropped; whitespace ignored) when the piece starts with its words,
after nothing but variables and wrappers (`timeout 600`, `env`, `uv run`), and they are followed
only by flags, a flag's value that names no file and redirections: `make test` is not `make
test-quick`, `pytest` not `pytest -x tests/one.py` nor `pip install pytest`. A cell that chains
commands (those, or a lone `...` between them), or holds several in backticks with words between,
matches when every piece does. A file read counts only for a cell that names it as a read
(`Read …`, `Grep …`) or is the path alone.
It blocks at most MAX times per evaluator (a count file each, removed when its table holds,
so evaluators running at once don't reset each other), so one that can't get a row to hold
still ends; a count it can't read or write lets it go. Python standard library only; hooks.json
makes a crash refuse (the command ends in `|| exit 2`).
"""
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ceiling  # noqa: E402
import handback  # noqa: E402

EVALUATOR = "evaluator"
MAX = 3
CELL = re.compile(r"(?<!\\)\|")
CHAIN = re.compile(r"&&|\|\||;|\||(?:^|\s)(?:\.\.\.|…)(?:\s|$)")
RUN_CHAIN = re.compile(r"&&|\|\||;|\||\n|(?<![>&])&(?![&>])")
REDIRECT = re.compile(r"^\d*(>>?|<|>&|&>)")
WRAPPERS = {"time", "env", "nice", "timeout", "heavy", "exec", "command", "uv", "run", "sudo"}
FILE_LIKE = re.compile(r"/|\.\w+$")
READS = {"read", "grep", "glob"}
PASS = re.compile(r"^\W*pass(ed)?\b", re.I)
PLANNING = re.compile(r"^\W*plan(ning)?\b|\bplan checks for M\d+", re.I)
PLAN_TABLE = "| Result line | Planned check | Needs |"
FILE_TOOLS = {"Read": ("file_path",), "Grep": ("path",), "Glob": ("path",),
              "read_file": ("file_path",), "grep_search": ("path",), "glob": ("path",)}


def cells(line: str) -> list[str]:
    """The cells of one table row, `\\|` back to `|`."""
    return [c.replace("\\|", "|").strip() for c in CELL.split(line.strip().strip("|"))]


def has_table(report: str, column: str = "verdict") -> bool:
    """True when the report has a table header with that column (a Verdict one by default)."""
    return any(column in [c.replace("*", "").replace("`", "").strip().lower() for c in cells(line)]
               for line in report.splitlines() if line.lstrip().startswith("|"))


def task(transcript: Path) -> str:
    """The task the subagent was given: the text of its transcript's first user message."""
    with transcript.open(errors="replace") as f:
        for line in f:
            try:
                entry = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if not isinstance(entry, dict) or entry.get("type") != "user":
                continue
            message = entry.get("message")
            parts = message.get("parts") if isinstance(message, dict) else None
            return " ".join(str(b.get("text", "")) for b in parts or [] if isinstance(b, dict) and "text" in b)
    return ""


def pass_rows(report: str) -> list[tuple[str, str]]:
    """(Result line, Command cell) of each row whose Verdict is `pass`, by the table's header."""
    verdict = command = None
    rows = []
    for line in report.splitlines():
        if not line.lstrip().startswith("|"):
            continue
        row = cells(line)
        names = [c.replace("*", "").replace("`", "").strip().lower() for c in row]
        if "verdict" in names:
            verdict = names.index("verdict")
            command = next((i for i, n in enumerate(names) if n.startswith("command")), None)
            continue
        if verdict is None or len(row) <= verdict:
            continue
        if PASS.match(row[verdict].replace("*", "").replace("`", "")):  # no Command column: nothing ran
            rows.append((row[0], row[command] if command is not None and command < len(row) else ""))
    return rows


def evidence(transcript: Path) -> tuple[list[str], list[str]]:
    """(shell commands, file paths) of a subagent transcript."""
    commands, paths = [], []
    for line in transcript.read_text(errors="replace").splitlines():
        try:
            entry = json.loads(line)
        except (ValueError, AttributeError, RecursionError):
            continue
        if not isinstance(entry, dict):
            continue
        message = entry.get("message")
        parts = message.get("parts") if isinstance(message, dict) else None
        for part in parts if isinstance(parts, list) else []:
            if not isinstance(part, dict) or not isinstance(part.get("functionCall"), dict):
                continue
            call = part["functionCall"]
            args = call.get("args") or {}
            if call.get("name") in ("Bash", "run_shell_command"):
                commands.append(str(args.get("command", "")))
            for key in FILE_TOOLS.get(call.get("name"), ()):
                if args.get(key):
                    paths.append(str(args[key]))
    return commands, paths


def squash(text: str) -> str:
    return " ".join(text.replace("`", " ").split())


def prefix_ok(word: str) -> bool:
    """A word that may come before the named command: a variable, a wrapper or its argument."""
    return bool(re.match(r"^\w+=", word)) or word in WRAPPERS or word.startswith("-") or bool(
        re.match(r"^\d+(\.\d+)?[smhd]?$", word))


def names(piece: str, run: str) -> bool:
    """True when `run` is the command `piece` names: its words, after only variables and
    wrappers, followed only by flags, a flag's value that names no file and redirections."""
    want, got = piece.split(), run.split()
    for i in range(len(got) - len(want) + 1):
        if got[i:i + len(want)] != want or not all(prefix_ok(w) for w in got[:i]):
            continue
        after_flag, target = want[-1].startswith("-"), False
        for word in got[i + len(want):]:
            redirect = REDIRECT.match(word)
            if redirect:
                after_flag, target = False, redirect.end() == len(word)
            elif target:
                target = False
            elif word.startswith("-"):
                after_flag = True
            elif after_flag and not FILE_LIKE.search(word.strip("'\"")):
                after_flag = False
            else:
                break
        else:
            return True
    return False


def runs_of(commands: list[str]) -> list[str]:
    """Each command the evaluator ran, split into its pieces."""
    return [p for p in (squash(r).strip("() ") for c in commands for r in RUN_CHAIN.split(c)) if p]


def ran(cell: str, runs: list[str], paths: list[str]) -> bool:
    """True when the Command cell names a command that was run or a file that was read."""
    text = squash(cell)
    if not re.search(r"\w", text):
        return False
    spans = re.findall(r"`([^`]+)`", cell)  # `a` and `b`: the commands, not the words between
    pieces = [p for p in (squash(p).strip("() ") for s in spans or [cell] for p in CHAIN.split(s)) if p]
    if pieces and all(any(names(p, r) for r in runs) for p in pieces):
        return True
    words = [w.strip("'\"(),") for w in text.split()]
    if len(words) > 1 and words[0].lower() not in READS:
        return False
    return any(p == w or p.endswith("/" + w.removeprefix("./"))
               for p in paths for w in words if "." in w or "/" in w)


def decide(event: dict, data_dir: Path) -> str | None:
    """The block reason, or None to let the evaluator stop."""
    if not str(event.get("agent_type", "")).endswith(EVALUATOR):
        return None
    given = event.get("agent_transcript_path")
    if given and Path(given).is_file():
        transcript = Path(given)
    else:
        transcript = ceiling.transcript_of(event) if event.get("transcript_path") else None
    if transcript is None or not transcript.is_file():
        return None
    report = handback.to_check(event, transcript)
    if report is None or (event.get("hook_event_name") == "SubagentStop" and not report.strip()):
        return None  # at its stop, no text yet: a hand-back the transcript doesn't show yet, delivered already
    verdict = has_table(report)
    planning = not verdict and bool(PLANNING.search(task(transcript).lstrip()))
    table = verdict or (planning and has_table(report, "planned check"))
    bad = []
    if table and not planning:
        rows = pass_rows(report)
        if rows:
            commands, paths = evidence(transcript)
            runs = runs_of(commands)
            bad = [line for line, cell in rows if not ran(cell, runs, paths)]
    who = str(event.get("agent_id") or event.get("session_id") or "")
    counts = data_dir / "evaluator-counts" / (re.sub(r"[^\w.-]", "_", who) or "_")
    try:  # a count that can't be kept would refuse forever: let it go instead
        n = int(counts.read_text() or 0) if counts.exists() else 0
        if table and not bad:
            counts.unlink(missing_ok=True)
            return None
        if n >= MAX:
            return None
        counts.parent.mkdir(parents=True, exist_ok=True)
        counts.write_text(str(n + 1))
    except (OSError, ValueError):
        return None
    if not table and planning:
        return ("Your planning report has no table of planned checks. Hand back this table, one row per "
                f"Result line: {PLAN_TABLE}, with `nothing` under Needs for a line you can check as worded.")
    if not table:
        return ("Your report has no result table. Hand back the table: one row per Result line "
                "(Result line | Verdict | Command | Output), not a word or a summary in its place.")
    return ("These rows say `pass`, but their Command cell is not a command you ran or a file you read: "
            + "; ".join(f"`{line}`" for line in bad)
            + ". Run the command now, or change the verdict to `not checked`, and put in the Command "
            "column exactly the command you ran. Then hand back the whole table again.")


def main():
    data_dir = Path(os.environ.get("CLAUDE_PLUGIN_DATA") or Path.home() / ".cache" / "milestone-flow")
    event = json.load(sys.stdin)
    reason = decide(event, data_dir)
    if reason:
        print(json.dumps(handback.refusal(event, reason)))


if __name__ == "__main__":
    main()
