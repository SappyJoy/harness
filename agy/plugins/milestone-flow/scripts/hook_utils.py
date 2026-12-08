#!/usr/bin/env python3
"""Shared helpers for milestone-flow hooks (`inbox_watch`, `compaction_guard`, `command_guard`, `orchestrator_guard`, `model_profile`, `heavy_hint`).

Provides milestone-flow repo detection (`uses_method`, `project_root`), atomic
writes (`write_atomic`), `injectSteps` formatting (`inject`), native `agy 1.5.22`
`rootConversationId` subagent detection (`is_subagent`, `subagent_type`),
transcript `tool_calls` arg decoding (`decode_tool_arg`), and transcript
prompt-usage scanning (`latest_prompt_usage`).
"""

from __future__ import annotations

from collections.abc import Mapping
import json
import os
from pathlib import Path
from typing import Any

TAIL_BYTES = 262_144


def uses_method(root: Path) -> bool:
    return (root / "ROADMAP.md").is_file() and (root / ".agent" / "milestones").is_dir()


def project_root(folder: Path) -> Path:
    for parent in folder.parents:
        if parent.name == "worktrees" and parent.parent.name in (".agents", ".claude"):
            return parent.parent.parent
    return folder


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def inject(text: str) -> dict[str, Any]:
    return {"injectSteps": [{"systemMessage": {"systemMessage": text}}]}


def decode_tool_arg(value: Any) -> Any:
    """Decode `agy` transcript `tool_calls[].args` values (JSON-encoded strings)."""
    if (
        isinstance(value, str)
        and len(value) >= 2
        and ((value[0] == '"' and value[-1] == '"') or (value[0] == "{" and value[-1] == "}") or (value[0] == "[" and value[-1] == "]"))
    ):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


def is_subagent(
    event: Mapping[str, Any] | None = None,
    *,
    env: Mapping[str, str] | None = None,
) -> bool:
    """Race-free subagent check using native `agy 1.5.22` `rootConversationId`."""
    source_env = os.environ if env is None else env
    if source_env.get("MILESTONE_FLOW_SUBAGENT_ROLE", "").strip():
        return True
    if not event:
        return False
    conv_id = str(event.get("conversationId") or "").strip()
    root_id = str(event.get("rootConversationId") or "").strip()
    if conv_id and root_id:
        return root_id != conv_id
    # Minimal fallback when synthetic payloads omit rootConversationId.
    if "lastUserInput" in event and not str(event.get("lastUserInput") or "").strip():
        return True
    return False


def _brain_dir(event: Mapping[str, Any], conv_id: str) -> Path | None:
    art_raw = str(event.get("artifactDirectoryPath") or "").strip()
    if art_raw:
        art = Path(art_raw)
        if art.name == conv_id:
            return art.parent
    tr_raw = str(event.get("transcriptPath") or "").strip()
    if tr_raw:
        tr = Path(tr_raw)
        if len(tr.parents) >= 4 and tr.parents[2].name == conv_id:
            return tr.parents[3]
    return None


def subagent_type(
    event: Mapping[str, Any] | None,
    *,
    brain_dir: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> str | None:
    """Return subagent `typeName` (e.g. 'self', 'milestone-reviewer') or None if top-level."""
    source_env = os.environ if env is None else env
    role = source_env.get("MILESTONE_FLOW_SUBAGENT_ROLE", "").strip()
    if role:
        return role
    if not event or not is_subagent(event, env=source_env):
        return None
    conv_id = str(event.get("conversationId") or "").strip()
    root_id = str(event.get("rootConversationId") or "").strip()
    if not conv_id or not root_id:
        return ""
    brain = brain_dir if brain_dir is not None else _brain_dir(event, conv_id)
    if brain is None:
        return ""
    queue = [root_id]
    seen = {root_id}
    for _ in range(3):
        nxt: list[str] = []
        for parent_id in queue:
            sub_dir = brain / parent_id / ".system_generated" / "subagents"
            if not sub_dir.is_dir():
                continue
            target = sub_dir / f"{conv_id}.json"
            if target.is_file():
                try:
                    data = json.loads(target.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    return ""
                desc = data.get("subagentDescriptor") if isinstance(data, dict) else None
                if isinstance(desc, dict) and isinstance(desc.get("typeName"), str):
                    return desc["typeName"].strip()
                return ""
            try:
                children = list(sub_dir.glob("*.json"))
            except OSError:
                continue
            for child in children:
                cid = child.stem
                if cid not in seen:
                    seen.add(cid)
                    nxt.append(cid)
        if not nxt:
            break
        queue = nxt
    return ""


def _scan_lines_for_usage(lines: list[str]) -> tuple[int, str, int | None] | None:
    for line in reversed(lines):
        if '"PLANNER_RESPONSE"' not in line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict) or obj.get("type") != "PLANNER_RESPONSE":
            continue
        used = int(obj.get("input_tokens") or 0) + int(obj.get("cache_read_tokens") or 0)
        if used <= 0:
            continue
        return used, str(obj.get("model") or ""), obj.get("step_index")
    return None


def latest_prompt_usage(transcript_path: Path) -> tuple[int, str, int | None] | None:
    """Return `(prompt_tokens, model, step_index)` from the last `PLANNER_RESPONSE`."""
    try:
        size = transcript_path.stat().st_size
    except OSError:
        return None
    if size == 0:
        return None
    try:
        with transcript_path.open("rb") as fh:
            if size > TAIL_BYTES:
                fh.seek(size - TAIL_BYTES)
                lines = fh.read().decode("utf-8", errors="replace").splitlines()[1:]
                found = _scan_lines_for_usage(lines)
                if found is not None:
                    return found
                fh.seek(0)
            text = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return None
    return _scan_lines_for_usage(text.splitlines())
