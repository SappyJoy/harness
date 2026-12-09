#!/usr/bin/env python3
"""SessionStart and SubagentStart (runners) hook: a short note on the fleet, built from
~/.config/fleet/fleet.toml (or FLEET_LIST). Skips read-only/research/review subagents.
Standard library only, nothing Linux-only.

Input: the hook event as JSON on stdin. Output: hook JSON on stdout, or nothing.
"""
from __future__ import annotations

import json
import os
import shlex
import shutil
import sys
from pathlib import Path

import fleet_list

_PY_NAME = Path(sys.executable).name
_PY_CMD = _PY_NAME if shutil.which(_PY_NAME) else sys.executable
STATUS = f"{shlex.quote(_PY_CMD)} {shlex.quote(str(Path(__file__).resolve().with_name('fleet.py')))} status"
SKIP_SUBAGENT_TYPES = frozenset({
    "milestone-evaluator",
    "milestone-reviewer",
    "think-context",
    "think-research",
    "research",
    "explorer",
})


def should_inject(event: dict) -> bool:
    """Inject at SessionStart and for execution subagents; skip read-only/review/research subagents."""
    name = event.get("hook_event_name")
    if name == "SessionStart":
        return True
    if name != "SubagentStart":
        return False
    agent_type = str(event.get("agent_type") or "").strip().lower()
    return agent_type not in SKIP_SUBAGENT_TYPES


def specs(m) -> str:
    parts = [m.gpus if m.gpus and m.gpus != "none" else "", f"{m.ram} RAM" if m.ram else "", m.owner]
    return ", ".join(p for p in parts if p)


def ways(m) -> str:
    if not m.ways:
        return "No way in yet"
    each = ", ".join(f"`ssh {w.ssh}` ({'files ok' if w.files else 'commands only, no files'})" for w in m.ways)
    return f"Ways, first that's up: {each}" if len(m.ways) > 1 else f"Way: {each}"


def other(m) -> str:
    head = f"- `{m.name}`" + (" (LAN only)" if m.lan_only else "") + f": {specs(m)}."
    use = f" Use it {m.prefer}." if m.prefer else f" {m.role[:1].upper()}{m.role[1:]}." if m.role else ""
    serves = f" Serves {', '.join(map(str, m.serves))}." if m.serves else ""
    return f"{head}{use}{serves} {ways(m)}."


def unconfigured_note(expected_path: Path, example_path: Path) -> str:
    return (
        f"Fleet is not configured yet (no ~/.config/fleet/fleet.toml). "
        f"When you want multi-machine routing, copy {example_path} to {expected_path} "
        f"(or set FLEET_LIST) and list your machines."
    )


def build(fleet, me, hostname, skill_name: str = "fleet") -> str:
    if not fleet.machines:
        return (
            f"Fleet config ({fleet.path}) has no machines listed yet. "
            f"Add [machines.<name>] entries (see {fleet_list.EXAMPLE}) when you want multi-machine routing."
        )
    if me:
        lines = [f"Fleet (the `{skill_name}` skill has the table): this machine is `{me.name}`, {me.about}"
                 f" ({specs(me)}): {me.role}."]
        if me.serves:
            lines.append(f"It serves {', '.join(map(str, me.serves))}.")
        if me.rules:
            lines.append(f"Its rules: {'; '.join(me.rules)}.")
    else:
        unnamed = [m.name for m in fleet.machines if not m.hostnames]
        lines = [f"Fleet (the `{skill_name}` skill has the table): this machine (hostname `{hostname}`) is not in "
                 f"the fleet list ({fleet.path})."
                 + (f" If it is {' or '.join(f'`{n}`' for n in unnamed)}, add \"{hostname}\" to that entry's "
                    f"hostnames; otherwise" if unnamed else "")
                 + f" add a [machines.<name>] entry with hostnames = [\"{hostname}\"]."]
    lines.append(f"The other machines, from here (`{STATUS}` shows which are up now, by which way, "
                 "GPU memory free and whose processes, RAM and disk):")
    lines += [other(m) for m in fleet.machines if m is not me]
    if fleet.house_rules:
        lines.append("House rules: " + " ".join(fleet.house_rules))
    lines.append("A copy (scp, rsync, sftp) over a way with no files is refused.")
    return "\n".join(lines)


def main() -> int:
    try:
        raw = sys.stdin.buffer.read().decode("utf-8")
        event = json.loads(raw)
    except (ValueError, UnicodeDecodeError, OSError):
        return 0
    if not isinstance(event, dict) or not should_inject(event):
        return 0
    name = event.get("hook_event_name")
    try:
        fleet = fleet_list.load()
        hostname = fleet_list.this_hostname()
        note = build(fleet, fleet.here(hostname), hostname, skill_name="fleet")
    except fleet_list.NotConfiguredError as e:
        note = unconfigured_note(e.expected_path, e.example_path)
    except (OSError, ValueError) as e:
        cfg = os.environ.get("FLEET_LIST") or str(fleet_list.default_user_config())
        note = f"Fleet: the fleet list can't be read ({e}); fix {cfg}."
    print(json.dumps({"hookSpecificOutput": {"hookEventName": name, "additionalContext": note}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
