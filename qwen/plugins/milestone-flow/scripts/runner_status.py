#!/usr/bin/env python3
"""Runner status on demand: what each running milestone runner is doing, from its transcript.

  runner_status.py            one line per running runner, then its detail
  runner_status.py --json     the same as JSON (what the control board shows)

For tests: --home DIR (default: the home folder), --cache DIR (default: $XDG_CACHE_HOME
or ~/.cache), --now EPOCH_SECONDS.

A runner is a subagent transcript, `<account>/projects/<project>/subagents/<session>/
agent-*.jsonl`, whose `.meta.json` names the agent type `runner`. It is
running while its last assistant entry is not a report (`Status: merged|ready|gate|waiting on
you|waiting on a job|needs the user|over its ceiling`) and the user did not
interrupt it; one idle for more than STALE_HOURS is history.

The JSON row has `label` ("M7 · 2/4 steps"), `short` (the action and tokens, for a narrow
board row), `summary` (the full line's tail), `line` and `detail` (lines of text), `ceiling_pct`
(its share of its ceiling, ceiling.py; None when the run has none).

Per runner: the milestone and its steps ticked (the Plan of its milestone file in the
checkout it works in), its last action, the minutes since it last acted, new tokens so
far (input + cache creation + output, once per request id; cache reads aren't counted),
the account's seven-day usage next to the run's stop, if its task text names one
("reaches 77", "seven-day 80%").

State: "working" (a tool runs or the model thinks), "waiting" (it sleeps on a command or
a notice, or a subagent it started works), "stalled" (no entry for STALL_WORKING minutes while working, STALL_WAITING
while waiting). A runner whose last call is `job_wait.py <PID> <log>` waits on that job, and is never stalled: the job
may run for hours (the action reads "waiting on job <PID> <log>"). Reads files only: no Qwen call, no token, nothing posted anywhere.
"""

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ceiling  # noqa: E402

RUNNER = "runner"
STALE_HOURS = 12  # as inbox_watch.RUNNER_TTL_SECONDS: a runner idle longer is forgotten
STALL_WORKING = 10  # minutes
STALL_WAITING = 30
TAIL_BYTES = 200_000
RECENT = 8  # actions in the detail
REPORT = re.compile(r"^\s*Status:\s*(merged|ready|gate|waiting on you|waiting on a job|needs the user|over its ceiling)\b", re.M | re.I)
WAIT_COMMAND = re.compile(r"(^|[;&|]\s*)(sleep|until)\b")
JOB_WAIT = re.compile(r"\bjob_wait\.py\s+(\d+)\s+(\S+)")
WAIT_TOOLS = {"Monitor", "TaskOutput", "ScheduleWakeup", "Agent", "Task",
              "monitor", "agent", "loop_wakeup", "cron_create"}  # agent: a subagent works meanwhile
STOP = (re.compile(r"reaches\s+(\d{1,3})\b"), re.compile(r"seven-day\s+(\d{1,3})\s*%"))
MILESTONE = re.compile(r"\bM\d+\b")
PLAN_STEP = re.compile(r"^- \[([ xX])\]")


def epoch(stamp) -> float | None:
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return None


def parse(lines) -> list[dict]:
    entries = []
    for line in lines:
        try:
            entry = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(entry, dict) and entry.get("type") in ("user", "assistant", "tool_result"):
            entries.append(entry)
    return entries


def blocks(entry: dict) -> list[dict]:
    """The entry's parts as blocks: text, tool_use (functionCall) and tool_result
    (functionResponse), the shapes the rest of this file reads."""
    message = entry.get("message")
    parts = message.get("parts") if isinstance(message, dict) else None
    out = []
    for p in parts if isinstance(parts, list) else []:
        if not isinstance(p, dict):
            continue
        if isinstance(p.get("functionCall"), dict):
            fc = p["functionCall"]
            out.append({"type": "tool_use", "id": fc.get("id"), "name": fc.get("name"), "input": fc.get("args")})
        elif isinstance(p.get("functionResponse"), dict):
            fr = p["functionResponse"]
            resp = fr.get("response")
            out.append({"type": "tool_result", "tool_use_id": fr.get("id"),
                        "content": resp.get("output") if isinstance(resp, dict) else resp})
        elif "text" in p and not p.get("thought"):
            out.append({"type": "text", "text": p["text"]})
    return out


def tail_entries(path: Path) -> list[dict]:
    with path.open("rb") as f:
        f.seek(0, os.SEEK_END)
        start = max(0, f.tell() - TAIL_BYTES)
        f.seek(start)
        lines = f.read().decode(errors="replace").split("\n")
    return parse(lines[1:] if start else lines)  # the first line may be cut


def ending(entries: list[dict]) -> str | None:
    """"report" when the last assistant entry reports, "stopped" when the user
    interrupted after it, else None: the runner is still at it."""
    last, interrupted = None, False
    for entry in entries:
        if entry.get("type") == "assistant":
            last, interrupted = entry, False  # it worked again after an interrupt
        elif last is not None and not entry.get("isMeta"):
            texts = [str(b.get("text")) for b in blocks(entry) if b.get("type") == "text"]
            if any(t.startswith("[Request interrupted") for t in texts):
                interrupted = True
            elif texts:
                interrupted = False  # the user wrote again (a result of a tool is no text)
    if interrupted:
        return "stopped"
    for block in blocks(last) if last else []:
        if block.get("type") == "tool_use" and block.get("name") == "SubagentHandback":
            return "report"
        if block.get("type") == "text" and REPORT.search(str(block.get("text"))):
            return "report"
    return None


def action(name: str, args) -> str:
    """The call in a few words: `Edit board.py`, `Bash: make check`."""
    args = args if isinstance(args, dict) else {}
    name = name.rsplit("__", 1)[-1]
    path = args.get("file_path") or args.get("path")
    if path:
        return f"{name} {Path(str(path)).name}"
    what = args.get("description") or args.get("command") or args.get("skill") or args.get("prompt") or ""
    what = " ".join(str(what).split())
    return f"{name}: {what[:48]}" if what else name


def is_wait(name: str, args) -> bool:
    command = args.get("command") if isinstance(args, dict) else None
    return name in WAIT_TOOLS or (name in ("Bash", "run_shell_command") and bool(WAIT_COMMAND.search(str(command or ""))))


def plan_steps(cwd: str, milestone: str | None) -> tuple[int, int, str] | None:
    """(ticked, total, title) of the milestone file's Plan, in the checkout at `cwd`."""
    for folder in ("milestones", "archive"):
        for path in sorted((Path(cwd) / ".agent" / folder).glob(f"{milestone}-*.md")) if milestone else []:
            try:
                lines = path.read_text(errors="replace").split("\n")
            except OSError:
                continue
            title = re.sub(r"^# M\d+ ?(🚦 )?", "", lines[0]) if lines else ""
            steps, inside = [], False
            for line in lines:
                inside = line[3:].strip() == "Plan" if line.startswith("## ") else inside
                match = PLAN_STEP.match(line) if inside else None
                if match:
                    steps.append(match.group(1) != " ")
            return sum(steps), len(steps), title
    return None


def project_of(cwd: str) -> tuple[str, str]:
    for folder in (Path(cwd), *Path(cwd).parents):
        if (folder / "ROADMAP.md").is_file() and (folder / ".agent" / "milestones").is_dir():
            return folder.name, str(folder)
    return Path(cwd).name, cwd


def week_percent(cache: Path, account: str, now: float) -> int | None:
    """The seven-day window the status line saved (line 2, first number); None once it reset."""
    try:
        percent, reset = (cache / "claude-usage" / account).read_text().splitlines()[1].split()[:2]
        return int(percent) if float(reset) > now else None
    except (OSError, IndexError, ValueError):
        return None


def first_prompt(entries: list[dict]) -> str:
    for entry in entries:
        if entry.get("type") == "user":
            return "".join(str(b.get("text", "")) for b in blocks(entry) if b.get("type") == "text")
    return ""


def ago(seconds: float) -> str:
    minutes = int(seconds // 60)
    if minutes < 1:
        return "just now"
    return f"{minutes}m ago" if minutes < 60 else f"{minutes // 60}h{minutes % 60:02d}m ago"


def thousands(tokens: int) -> str:
    return f"{tokens / 1e6:.1f}M" if tokens >= 1_000_000 else f"{round(tokens / 1000)}k" if tokens >= 1000 else str(tokens)


def summarize(path: Path, entries: list[dict], meta: dict, account: str, cache: Path, now: float) -> dict:
    pending, calls = {}, []
    stamps, last_kind = [], None
    cwd = None
    for entry in entries:
        stamp = epoch(entry.get("timestamp"))
        stamps += [stamp] if stamp else []
        cwd = cwd or entry.get("cwd")
        if entry.get("type") == "assistant":
            for block in blocks(entry):
                last_kind = block.get("type")
                if block.get("type") == "tool_use":
                    call = (block.get("name") or "?", block.get("input"), stamp)
                    pending[block.get("id")] = call
                    calls.append(call)
        else:
            for block in blocks(entry):
                pending.pop(block.get("tool_use_id"), None) if block.get("type") == "tool_result" else None
                last_kind = "result" if block.get("type") == "tool_result" else last_kind
    idle = max(0.0, now - (max(stamps) if stamps else path.stat().st_mtime))
    latest = list(pending.values())[-1] if pending else None
    if latest:
        waits = is_wait(latest[0], latest[1])
    else:
        waits = last_kind == "text"
    state = "waiting" if waits else "working"
    job = JOB_WAIT.search(str((calls[-1][1] or {}).get("command", ""))) if calls and isinstance(calls[-1][1], dict) else None
    if idle >= 60 * (STALL_WAITING if waits else STALL_WORKING) and not job:
        state = "stalled"
    if job:
        state = "waiting"
    doing = f"waiting on job {job.group(1)} {job.group(2)}" if job else action(*calls[-1][:2]) if calls else "starting"

    prompt = first_prompt(entries)
    milestone = next(iter(MILESTONE.findall(str(meta.get("description") or ""))), None) or next(
        iter(MILESTONE.findall(prompt)), None
    )
    project, project_path = project_of(cwd or "")
    plan = plan_steps(project_path, milestone)
    stop = next((int(m.group(1)) for rx in STOP for m in [rx.search(prompt)] if m), None)
    week = week_percent(cache, account, now)
    used = ceiling.add(ceiling.new_state(), entries)
    total_tokens = sum(used["tokens"].values())
    try:
        raised = ceiling.raise_factor(prompt, ceiling.milestone_text(project_path, milestone or ""))
    except OSError:
        raised = ceiling.raise_factor(prompt)
    cap = ceiling.share(used, raised)
    cap_text = f"{cap['pct']}% of ceiling" if cap else "no ceiling"
    started = epoch(entries[0].get("timestamp")) if entries else None

    label = (milestone or "runner") + (f" · {plan[0]}/{plan[1]} steps" if plan and plan[1] else "")
    budget = "" if week is None else f"week {week}%" + (f", stop at {stop}%" if stop else "")
    summary = f"{doing} · {ago(idle)} · {thousands(total_tokens)} tokens · {cap_text}" + (f" · {budget}" if budget else "")
    short = f"{doing} · {thousands(total_tokens)} tokens" + (f" · week {week}/{stop}%" if stop and week is not None else "")
    detail = [
        f"{project} · {milestone or 'runner'}" + (f" {plan[2]}" if plan and plan[2] else ""),
        f"state    {state}" + (" (no sign of life; was waiting)" if state == "stalled" and waits else ""),
        f"steps    {plan[0]} of {plan[1]} ticked" if plan else "steps    no milestone file found",
        f"now      {doing}",
        f"last     {ago(idle)}",
        f"running  {ago(now - started).removesuffix(' ago')}" if started else "running  ?",
        f"tokens   {total_tokens:,} new (cache reads not counted)",
        f"ceiling  {cap['pct']}%: {thousands(cap['tokens'])} of {thousands(cap['limit_tokens'])} tokens, "
        f"{cap['hours']:.1f} of {cap['limit_hours']:g} hours of work" if cap else "ceiling  none for this run",
        f"budget   {budget}" if budget else "budget   no current usage saved",
        "recent",
        *[f"  {action(n, a)}" for n, a, _ in calls[-RECENT:][::-1]],
    ]
    return {
        "id": path.stem.removeprefix("agent-"),
        "project": project,
        "project_path": project_path,
        "milestone": milestone,
        "label": label,
        "state": state,
        "action": doing,
        "idle": int(idle),
        "steps_done": plan[0] if plan else None,
        "steps_total": plan[1] if plan else None,
        "tokens": total_tokens,
        "ceiling_pct": cap["pct"] if cap else None,
        "week_pct": week,
        "stop_pct": stop,
        "started": started,
        "transcript": str(path),
        "summary": summary,
        "short": short,
        "line": f"{project:<14} {label:<22} {state:<8} {summary}",
        "detail": detail,
    }


def runner_transcripts(configs: list[Path], now: float):
    """(transcript, meta, account) of every runner changed within STALE_HOURS, once each."""
    seen = set()
    for config in configs:
        for meta_path in (config / "projects").glob("*/subagents/**/agent-*.meta.json"):
            path = meta_path.with_name(meta_path.name.removesuffix(".meta.json") + ".jsonl")
            try:
                if now - path.stat().st_mtime >= STALE_HOURS * 3600:
                    continue  # most of the hundreds of old ones end here, unread
                meta = json.loads(meta_path.read_text())
            except (OSError, ValueError):
                continue
            if isinstance(meta, dict) and str(meta.get("agentType", "")).endswith(RUNNER) and path.resolve() not in seen:
                seen.add(path.resolve())
                yield path, meta, config.name.lstrip(".")


def collect(home: Path, cache: Path, now: float) -> list[dict]:
    """The running runners of every account, the one idle for the shortest time first."""
    configs = [d for d in [home / ".qwen"] if d.is_dir()]
    found = []
    for path, meta, account in runner_transcripts(configs, now):
        try:
            if ending(tail_entries(path)):
                continue
            with path.open(errors="replace") as f:
                entries = parse(f)
            if ending(entries):
                continue
            found.append(summarize(path, entries, meta, account, cache, now))
        except OSError:  # Qwen cleaned the transcript up meanwhile
            continue
        except (ValueError, TypeError, AttributeError) as err:  # a line of a shape nobody expected
            print(f"runner_status: skipped {path.name}: {err!r}", file=sys.stderr)
    return sorted(found, key=lambda r: r["idle"])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--home", type=Path, default=Path.home())
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--now", type=float, default=None)
    args = parser.parse_args()
    cache = args.cache or Path(os.environ.get("XDG_CACHE_HOME") or args.home / ".cache")
    runners = collect(args.home, cache, args.now if args.now is not None else time.time())
    if args.json:
        sys.stdout.write(json.dumps(runners, ensure_ascii=False))
    elif not runners:
        print("No runner is working.")
    for runner in runners if not args.json else []:
        print(runner["line"])
        print("\n".join("  " + line for line in runner["detail"]), end="\n\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
