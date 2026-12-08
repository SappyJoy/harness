#!/usr/bin/env python3
"""A ceiling for each milestone runner: past it, the runner is told once to hand back.

The ceilings, per model, are CEILINGS below: new tokens (input + cache creation + output,
once per request id, as runner_status.py counts them) and hours of work (the time between
the transcript's entries, a pause longer than GAP counted as GAP: a wait on a job is not
work). They are about three times the median past runner of this machine (M79).

Raised by a line `Ceiling: none` or `Ceiling: <n>x` (a multiple), in the runner's task
(the main session writes it from the user's "go, no ceiling") or else in the milestone file.

PostToolUse hook, for a `runner` subagent only: reads what its transcript
gained since the last call (state in $CLAUDE_PLUGIN_DATA or ~/.cache/milestone-flow,
under ceilings/), and the first time the runner is past its ceiling adds a note to its
context. Silent for everything else, and fails open: no output on an error.

Library: add(state, entries), share(state, factor), raise_factor(*texts), limits(model).
CLI: ceiling.py --measure [--home DIR] [--skip TEXT ...]: per model, the past runners'
median, p90 and max, read from the transcripts (counts and times only).
"""

import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

RUNNER = "runner"  # the agent type 0.x records (the requested subagent_type)
CEILINGS = {  # model family: (new tokens, hours of work); about 3x the median runner (M79's Log)
    "qwen4-max": (1_200_000, 2.5),  # starts at the Claude sonnet budget; --measure recalibrates
}
FALLBACK = "qwen4-max"  # a model not in CEILINGS
GAP = 600  # seconds
KEEP_DAYS = 14  # a runner's state file older than this is removed
RAISE = re.compile(r"^\s*Ceiling:\s*(none|\d+(?:\.\d+)?)\s*x?\s*$", re.M | re.I)
MILESTONE = re.compile(r"\bM\d+\b")

NOTE = """\
You are past this runner's ceiling ({what}). Finish the step you are on, commit, add to the \
milestone's Log where you stand and what is left, and report `Status: over its ceiling` with \
those lines: a fresh runner goes on from the branch. Don't start another step."""


def family(model: str) -> str:
    return "qwen4-max" if "qwen" in model else model


def limits(model: str | None) -> tuple[int, float]:
    return CEILINGS.get(family(model or ""), CEILINGS[FALLBACK])


def epoch(stamp) -> float | None:
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return None


def new_state() -> dict:
    return {"offset": 0, "tokens": {}, "work": 0.0, "last": None, "models": {}, "prompt": None}


def count(usage: dict, key: str) -> int:
    """A usage count, or 0 for anything not a number: one odd line must not hide a runner."""
    try:
        return int(usage.get(key) or 0)
    except (TypeError, ValueError):
        return 0


def add(state: dict, entries) -> dict:
    """`state` with the transcript entries (dicts) folded in."""
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("type") not in ("user", "assistant"):
            continue
        stamp = epoch(entry.get("timestamp"))
        if stamp is not None:
            if state["last"] is not None:
                state["work"] += min(GAP, max(0.0, stamp - state["last"]))
            state["last"] = stamp
        message = entry.get("message") if isinstance(entry.get("message"), dict) else {}
        if entry.get("type") == "user" and state["prompt"] is None:
            parts = message.get("parts")
            state["prompt"] = "".join(
                str(b.get("text", "")) for b in parts or [] if isinstance(b, dict) and "text" in b)
        if entry.get("type") != "assistant":
            continue
        model = entry.get("model")
        if isinstance(model, str) and not model.startswith("<"):
            state["models"][model] = state["models"].get(model, 0) + 1
        usage, key = entry.get("usageMetadata"), entry.get("uuid")
        if isinstance(usage, dict) and isinstance(key, str):
            prompt = count(usage, "promptTokenCount")
            cached = count(usage, "cachedContentTokenCount")
            out = count(usage, "candidatesTokenCount")
            new = max(0, prompt - cached) + out
            state["tokens"][key] = max(state["tokens"].get(key, 0), new)
    return state


def model_of(state: dict) -> str | None:
    return max(state["models"], key=state["models"].get) if state["models"] else None


def raise_factor(*texts) -> float | None:
    """The multiple of the ceiling the first `Ceiling:` line sets: 1.0 without one, None for none."""
    for text in texts:
        match = RAISE.search(text or "")
        if match:
            if match.group(1).lower() == "none":
                return None
            return float(match.group(1)) or 1.0  # `Ceiling: 0x` would divide by zero
    return 1.0


def share(state: dict, factor: float | None) -> dict | None:
    """{pct, tokens, hours, limit_tokens, limit_hours} of the ceiling used, None with no ceiling."""
    if factor is None:
        return None
    max_tokens, max_hours = limits(model_of(state))
    tokens, hours = sum(state["tokens"].values()), state["work"] / 3600
    pct = max(tokens / (max_tokens * factor), hours / (max_hours * factor)) * 100
    return {"pct": round(pct), "tokens": tokens, "hours": hours,
            "limit_tokens": round(max_tokens * factor), "limit_hours": max_hours * factor}


def milestone_text(cwd: str, *texts) -> str:
    """The milestone file of the first `M<n>` in `texts`, in the project at or above `cwd`;
    in the archive too, where Finish moves it before the merge."""
    found = next((m for text in texts for m in MILESTONE.findall(text or "")), None)
    root = next((d for d in (Path(cwd), *Path(cwd).parents) if (d / ".agent" / "milestones").is_dir()), None)
    for folder in ("milestones", "archive") if found and root else ():
        for path in sorted((root / ".agent" / folder).glob(f"{found}-*.md")):
            return path.read_text(errors="replace")
    return ""


def description(transcript: Path) -> str:
    """The task's short description Qwen Code keeps beside the transcript."""
    try:
        return str(json.loads(transcript.with_name(transcript.name.removesuffix(".jsonl") + ".meta.json").read_text())
                   .get("description") or "")
    except (OSError, ValueError, AttributeError):
        return ""


def transcript_of(event: dict) -> Path | None:
    main = Path(str(event.get("transcript_path") or ""))
    name = f"agent-{event.get('agent_id')}.jsonl"
    if main.name == name:
        return main
    # 0.x: projects/<hash>/chats/<session>.jsonl -> projects/<hash>/subagents/<session>/agent-<id>.jsonl
    sidecar = main.parent.parent / "subagents" / main.stem / name
    if sidecar.is_file():
        return sidecar
    return next(iter(sorted(main.parent.parent.glob(f"subagents/**/{name}"))), None)


def is_runner_transcript(path: Path) -> bool:
    """The sidecar's .meta.json names the agent type (0.x PostToolUse events carry no
    agent_type, only agent_id)."""
    try:
        meta = json.loads(path.with_name(path.name.removesuffix(".jsonl") + ".meta.json").read_text())
        return str(meta.get("agentType", "")).endswith(RUNNER)
    except (OSError, ValueError, AttributeError):
        return False


def read_more(path: Path, state: dict) -> list[dict]:
    """The whole lines appended since state["offset"], parsed; moves the offset past them."""
    with path.open("rb") as f:
        f.seek(state["offset"])
        chunk = f.read()
    end = chunk.rfind(b"\n") + 1
    state["offset"] += end
    entries = []
    for line in chunk[:end].split(b"\n"):
        try:
            entries.append(json.loads(line))
        except (ValueError, RecursionError):
            continue
    return entries


def on_tool_use(event: dict, data_dir: Path) -> str | None:
    """The note for a runner past its ceiling the first time, else None."""
    transcript = transcript_of(event)
    if transcript is None:
        return None
    state_path = data_dir / "ceilings" / f"{event.get('agent_id')}.json"
    try:
        state = json.loads(state_path.read_text())
        if not isinstance(state, dict) or set(new_state()) - set(state):
            raise ValueError("an older state")
    except (OSError, ValueError):
        state = new_state()
        for old in state_path.parent.glob("*.json"):
            if old.stat().st_mtime < time.time() - KEEP_DAYS * 86400:
                old.unlink(missing_ok=True)
    if state.get("told"):
        return None
    offset = state["offset"]
    add(state, read_more(transcript, state))
    if state["offset"] == offset:
        return None  # nothing new since the last call
    if state.get("description") is None:
        state["description"] = description(transcript)
    if not event.get("cwd"):
        return None
    texts = (state["description"], state["prompt"])
    used = share(state, raise_factor(state["prompt"], milestone_text(str(event["cwd"]), *texts)))
    note = None
    if used and used["pct"] >= 100:
        state["told"] = True
        note = NOTE.format(what=f"{used['tokens']:,} of {used['limit_tokens']:,} new tokens, "
                                f"{used['hours']:.1f} of {used['limit_hours']:g} hours of work")
    state_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = state_path.with_name(f"{state_path.name}.{os.getpid()}")
    tmp.write_text(json.dumps(state))
    os.replace(tmp, state_path)
    return note


def hook() -> int:
    raw = sys.stdin.read()
    if '"agent_id"' not in raw:
        return 0  # most calls: the main session's, no agent at work
    try:
        event = json.loads(raw)
        if event.get("hook_event_name") != "PostToolUse":
            return 0
        if not str(event.get("agent_type", "")).endswith(RUNNER):
            transcript = transcript_of(event)
            if transcript is None or not is_runner_transcript(transcript):
                return 0
        data_dir = Path(os.environ.get("CLAUDE_PLUGIN_DATA") or Path.home() / ".cache" / "milestone-flow")
        note = on_tool_use(event, data_dir)
    except (OSError, ValueError, TypeError, AttributeError, KeyError) as err:
        print(f"milestone-flow ceiling: {err!r}", file=sys.stderr)
        return 0
    if note:
        json.dump({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": note}}, sys.stdout)
    return 0


def measure(home: Path, skip: list[str]) -> str:
    """Per model family: the past runners' new tokens and hours of work, median, p90, max."""
    import statistics
    runs, seen = {}, set()
    for config in [home / ".qwen"]:
        if not config.is_dir():
            continue
        for meta in sorted((config / "projects").glob("*/subagents/**/agent-*.meta.json")):
            path = meta.with_name(meta.name.removesuffix(".meta.json") + ".jsonl")
            if any(s in str(path) for s in skip) or not path.exists() or path.resolve() in seen:
                continue
            try:
                if not str(json.loads(meta.read_text()).get("agentType", "")).endswith(RUNNER):
                    continue
                state = new_state()
                add(state, read_more(path, state))
            except (OSError, ValueError, AttributeError):
                continue
            seen.add(path.resolve())
            if state["tokens"]:
                runs.setdefault(family(model_of(state) or "?"), []).append(
                    (sum(state["tokens"].values()), state["work"] / 3600))
    lines = ["model    runners  tokens median / p90 / max      hours median / p90 / max   3x median"]
    for name, rows in sorted(runs.items()):
        tokens, hours = sorted(r[0] for r in rows), sorted(r[1] for r in rows)
        p90 = lambda xs: xs[min(len(xs) - 1, int(len(xs) * 0.9))]  # noqa: E731
        mt, mh = statistics.median(tokens), statistics.median(hours)
        lines.append(f"{name:<8} {len(rows):>7}  {mt:>9,.0f} / {p90(tokens):>9,} / {tokens[-1]:>10,}"
                     f"   {mh:>5.2f} / {p90(hours):>5.2f} / {hours[-1]:>5.2f}   {3 * mt:,.0f} tokens, {3 * mh:.1f} h")
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    if argv[:1] == ["--measure"]:
        home = Path(argv[argv.index("--home") + 1]) if "--home" in argv else Path.home()
        skip = [argv[i + 1] for i, a in enumerate(argv) if a == "--skip"]
        print(measure(home, skip))
        return 0
    return hook()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
