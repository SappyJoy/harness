#!/usr/bin/env python3
"""Shared stdlib helpers for Codex milestone-flow hooks.

Codex CLI 0.172.0 verified hook contracts:
- `SessionStart` (root only): `source` in startup|resume|clear|compact|fork; output
  `hookSpecificOutput: {hookEventName: "SessionStart", additionalContext: "..."}`.
- `UserPromptSubmit`: `prompt`, `session_id`, `turn_id`, `transcript_path`, `cwd`;
  output `hookSpecificOutput: {hookEventName: "UserPromptSubmit", additionalContext: "..."}`.
- `SubagentStart`: includes `agent_id` and `agent_type` (custom agent name).
- `PreToolUse`: `tool_name` ("apply_patch" | "Bash"), `tool_input` (`{"command": ...}`).
  Root sessions omit `agent_id`/`agent_type`; subagents include both. Deny output:
  `hookSpecificOutput: {hookEventName: "PreToolUse", permissionDecision: "deny",
  permissionDecisionReason: "..."}`.
- `PostCompact` / `PreCompact`: schema forbids `hookSpecificOutput` (`additionalProperties: false`).
"""
from __future__ import annotations

from collections.abc import Mapping
import json
import os
from pathlib import Path
import re
from typing import Any

TAIL_BYTES = 262_144

PATCH_HEADER_RE = re.compile(
    r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$",
    re.MULTILINE,
)


def uses_method(root: Path) -> bool:
    return (root / "ROADMAP.md").is_file() and (root / ".agent" / "milestones").is_dir()


def project_root(folder: Path) -> Path:
    resolved = folder.resolve()
    for candidate in (resolved, *resolved.parents):
        if candidate.parent.name == "worktrees" and candidate.parent.parent.name in (".agents", ".claude"):
            return candidate.parent.parent.parent
    return resolved


def track_worktree_root(folder: Path) -> Path | None:
    """Return the enclosing `.agents|claude/worktrees/track-*` root if inside one, else None."""
    resolved = folder.resolve()
    for candidate in (resolved, *resolved.parents):
        if (
            candidate.name.startswith("track-")
            and candidate.parent.name == "worktrees"
            and candidate.parent.parent.name in (".agents", ".claude")
        ):
            return candidate
    return None


def is_track_worktree(folder: Path) -> bool:
    """True when `folder` is inside a side-track worktree (`.agents|claude/worktrees/track-*`)."""
    return track_worktree_root(folder) is not None


def find_project_root(cwd: Path) -> Path | None:
    """Locate the enclosing milestone-flow root (unwrapping worktrees consistently)."""
    resolved = cwd.resolve()
    unwrapped = project_root(resolved)
    for candidate in (unwrapped, *unwrapped.parents):
        if uses_method(candidate):
            return candidate
    if unwrapped != resolved:
        for candidate in (resolved, *resolved.parents):
            if uses_method(candidate):
                return candidate
    return None


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def additional_context(event_name: str, text: str) -> dict[str, Any]:
    return {
        "hookSpecificOutput": {
            "hookEventName": event_name,
            "additionalContext": text,
        }
    }


def deny_pre_tool_use(reason: str) -> dict[str, Any]:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }


def is_subagent(
    event: Mapping[str, Any] | None = None,
    *,
    env: Mapping[str, str] | None = None,
) -> bool:
    """Deterministic Codex 0.172.0 subagent detection via `agent_id` / `agent_type`."""
    source_env = os.environ if env is None else env
    if source_env.get("MILESTONE_FLOW_SUBAGENT_ROLE", "").strip():
        return True
    if not event:
        return False
    if str(event.get("agent_id") or "").strip():
        return True
    if str(event.get("agent_type") or "").strip():
        return True
    if event.get("hook_event_name") in ("SubagentStart", "SubagentStop"):
        return True
    return False


def subagent_type(
    event: Mapping[str, Any] | None,
    *,
    env: Mapping[str, str] | None = None,
) -> str | None:
    """Return subagent `agent_type` (e.g. 'milestone-runner', 'milestone-reviewer') or None if root."""
    source_env = os.environ if env is None else env
    role = source_env.get("MILESTONE_FLOW_SUBAGENT_ROLE", "").strip()
    if role:
        return role
    if not event or not is_subagent(event, env=source_env):
        return None
    return str(event.get("agent_type") or "").strip()


def patch_paths(patch_text: str) -> list[str]:
    """Return every path referenced by Add/Update/Delete/Move headers in a Codex `apply_patch`."""
    if not isinstance(patch_text, str) or not patch_text:
        return []
    return [m.group(1).strip() for m in PATCH_HEADER_RE.finditer(patch_text) if m.group(1).strip()]


def session_id(event: Mapping[str, Any]) -> str:
    return str(
        event.get("session_id")
        or event.get("thread_id")
        or os.environ.get("CODEX_SESSION_ID", "")
    ).strip()


def latest_rollout_metrics(transcript_path: Path) -> tuple[int, int, str]:
    """Return `(step_count, latest_input_tokens, model)` from a Codex rollout JSONL tail."""
    try:
        size = transcript_path.stat().st_size
    except OSError:
        return 0, 0, ""
    if size == 0:
        return 0, 0, ""
    try:
        with transcript_path.open("rb") as fh:
            if size > TAIL_BYTES:
                fh.seek(size - TAIL_BYTES)
                lines = fh.read().decode("utf-8", errors="replace").splitlines()[1:]
            else:
                lines = fh.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return 0, 0, ""

    steps = 0
    latest_tokens = 0
    model = ""
    for line in lines:
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        typ = obj.get("type")
        payload = obj.get("payload")
        if not isinstance(payload, dict):
            continue
        ptyp = payload.get("type")
        if typ == "response_item" and ptyp in ("function_call", "custom_tool_call"):
            steps += 1
        elif typ == "event_msg" and ptyp == "token_count":
            info = payload.get("info")
            if isinstance(info, dict):
                usage = info.get("last_token_usage") or info.get("total_token_usage")
                if isinstance(usage, dict):
                    inp = int(usage.get("input_tokens") or 0)
                    if inp > 0:
                        latest_tokens = inp
        elif typ == "event_msg" and ptyp == "thread_settings_applied":
            ts = payload.get("thread_settings")
            if isinstance(ts, dict) and ts.get("model"):
                model = str(ts["model"])
    return steps, latest_tokens, model
