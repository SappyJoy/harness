#!/usr/bin/env python3
"""SessionStart hook: a short note on the fleet, built from ~/.config/fleet/fleet.toml (or FLEET_LIST).

Injects in top-level chats and `self` execution workers; skips read-only/research/review
subagents (`milestone-reviewer`, `milestone-evaluator`, `think-context`, `think-research`,
`research`, etc.) to avoid wasting turn-1 prompt tokens. Standard library only.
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


def _subagent_type(event: dict) -> str | None:
    """Return `None` for top-level sessions, or subagent `typeName` (`''` if unknown)."""
    conv_id = str(event.get("conversationId") or "").strip()
    root_id = str(event.get("rootConversationId") or "").strip()
    if conv_id and root_id:
        if conv_id == root_id:
            return None
    elif "lastUserInput" in event and not str(event.get("lastUserInput") or "").strip():
        return ""
    else:
        return None

    art_raw = str(event.get("artifactDirectoryPath") or "").strip()
    brain: Path | None = None
    if art_raw and Path(art_raw).name == conv_id:
        brain = Path(art_raw).parent
    else:
        tr = Path(str(event.get("transcriptPath") or ""))
        if len(tr.parents) >= 4 and tr.parents[2].name == conv_id:
            brain = tr.parents[3]
    if brain is None:
        return ""

    queue, seen = [root_id], {root_id}
    for depth in range(3):
        sub_dirs = []
        for pid in queue:
            sub_dir = brain / pid / ".system_generated" / "subagents"
            if not sub_dir.is_dir():
                continue
            target = sub_dir / f"{conv_id}.json"
            if target.is_file():
                try:
                    data = json.loads(target.read_text(encoding="utf-8"))
                    desc = data.get("subagentDescriptor") if isinstance(data, dict) else None
                    return str(desc.get("typeName") or "").strip() if isinstance(desc, dict) else ""
                except (OSError, json.JSONDecodeError):
                    return ""
            sub_dirs.append(sub_dir)
        if depth == 2:
            break
        nxt = []
        for sub_dir in sub_dirs:
            try:
                children = list(sub_dir.glob("*.json"))
            except OSError:
                continue
            for child in children:
                if child.stem not in seen:
                    seen.add(child.stem)
                    nxt.append(child.stem)
        if not nxt:
            break
        queue = nxt
    return ""


def should_inject(event: dict) -> bool:
    """Inject in top-level chats (`None`) and `self` execution workers only."""
    stype = _subagent_type(event)
    return stype is None or stype == "self"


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
    if not isinstance(event, dict) or event.get("hookEventName") != "SessionStart":
        return 0
    if not should_inject(event):
        return 0
    try:
        fleet = fleet_list.load()
        hostname = fleet_list.this_hostname()
        note = build(fleet, fleet.here(hostname), hostname)
    except fleet_list.NotConfiguredError as e:
        note = unconfigured_note(e.expected_path, e.example_path)
    except (OSError, ValueError) as e:
        cfg = os.environ.get("FLEET_LIST") or str(fleet_list.default_user_config())
        note = f"Fleet: the fleet list can't be read ({e}); fix {cfg}."
    print(json.dumps({"injectSteps": [{"systemMessage": {"systemMessage": note}}]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
