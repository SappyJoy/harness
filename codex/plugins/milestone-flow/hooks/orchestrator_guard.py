#!/usr/bin/env python3
"""PreToolUse hook: keep milestone-flow top-level orchestrators from editing code inline.

In a milestone-flow project (`ROADMAP.md` + `.agent/milestones/`), top-level Codex
orchestrator sessions may edit workflow/map docs directly (`ROADMAP.md`, `INBOX.md`,
`REVIEW.md`, `.no-brief`, `.agent/**`, `briefs/**`, `notes/**`, and `AGENTS.md` /
`CLAUDE.md` maps), while all code, config, test, and product edits belong to a
delegated `milestone-runner` subagent.

Subagents (detected deterministically via Codex 0.172.0 `agent_id`/`agent_type`) and
non-milestone-flow repos pass through silently. Escape hatches:
`MILESTONE_FLOW_ALLOW_INLINE_EDIT=1` or `MILESTONE_FLOW_ORCHESTRATOR_GUARD=off`.
"""
from __future__ import annotations

from collections.abc import Mapping
import json
import os
from pathlib import Path
import sys
from typing import Any

HOOKS_DIR = Path(__file__).resolve().parent
if str(HOOKS_DIR) not in sys.path:
    sys.path.insert(0, str(HOOKS_DIR))

import hook_utils  # noqa: E402

ALLOWED_ROOT_FILES = {"ROADMAP.md", "INBOX.md", "REVIEW.md", ".no-brief"}
ALLOWED_DIRS = {".agent", "briefs", "notes"}
ALLOWED_MAP_NAMES = {"AGENTS.md", "CLAUDE.md"}

MODE_ENV = "MILESTONE_FLOW_ORCHESTRATOR_GUARD"
BYPASS_ENV = "MILESTONE_FLOW_ALLOW_INLINE_EDIT"

DENY_REASON = (
    "Blocked by milestone-flow orchestrator guard: main session must not edit non-workflow "
    "file `{rel}` inline. Delegate code, config, test, and product edits to a "
    "`milestone-runner` subagent (subagents can edit all files). Direct main-session edits "
    "are allowed only for workflow/map docs (ROADMAP.md, INBOX.md, REVIEW.md, .no-brief, "
    ".agent/, briefs/, notes/, and AGENTS.md/CLAUDE.md maps)."
)


def _is_allowed_parts(parts: tuple[str, ...]) -> bool:
    if not parts:
        return True
    return (
        (len(parts) == 1 and parts[0] in ALLOWED_ROOT_FILES)
        or parts[0] in ALLOWED_DIRS
        or parts[-1] in ALLOWED_MAP_NAMES
    )


def is_workflow_path(root: Path, file_path: str | Path, cwd: Path | None = None) -> bool:
    """True if `file_path` is outside `root` or is an orchestrator-editable workflow/map doc."""
    raw = Path(file_path)
    if not raw.is_absolute():
        raw = (cwd if cwd is not None else root) / raw
    try:
        rel = raw.resolve().relative_to(root.resolve())
    except ValueError:
        return True
    parts = rel.parts
    if _is_allowed_parts(parts):
        return True
    if len(parts) > 3 and parts[0] in (".agents", ".claude") and parts[1] == "worktrees":
        return _is_allowed_parts(parts[3:])
    return False


def relative_display(root: Path, file_path: str | Path, cwd: Path | None = None) -> str:
    raw = Path(file_path)
    if not raw.is_absolute():
        raw = (cwd if cwd is not None else root) / raw
    try:
        return str(raw.resolve().relative_to(root.resolve()))
    except ValueError:
        return str(file_path)


def is_guard_enabled(env: Mapping[str, str] | None = None) -> bool:
    source_env = os.environ if env is None else env
    if source_env.get(BYPASS_ENV, "").strip().lower() in ("1", "true", "yes", "on"):
        return False
    if source_env.get(MODE_ENV, "").strip().lower() in ("off", "none", "0", "false"):
        return False
    return True


def target_paths(event: Mapping[str, Any]) -> list[str]:
    tool_name = str(event.get("tool_name") or "")
    tool_input = event.get("tool_input") or {}
    if not isinstance(tool_input, Mapping):
        return []
    if tool_name == "apply_patch":
        patch = tool_input.get("command") or tool_input.get("input") or ""
        return hook_utils.patch_paths(patch) if isinstance(patch, str) else []
    if tool_name in ("Write", "Edit"):
        raw = tool_input.get("file_path") or tool_input.get("path") or ""
        return [raw.strip()] if isinstance(raw, str) and raw.strip() else []
    return []


def on_pre_tool_use(
    event: Mapping[str, Any],
    root: Path | None = None,
    *,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any] | None:
    source_env = os.environ if env is None else env
    if not is_guard_enabled(source_env):
        return None
    if hook_utils.is_subagent(event, env=source_env):
        return None

    cwd = Path(str(event.get("cwd") or os.getcwd())).resolve()
    track_root = hook_utils.track_worktree_root(cwd)
    method_root = root if root is not None else hook_utils.find_project_root(cwd)
    if method_root is None or not hook_utils.uses_method(method_root):
        return None

    paths = target_paths(event)
    if not paths:
        return None

    for target in paths:
        raw = Path(target)
        resolved_target = raw.resolve() if raw.is_absolute() else (cwd / raw).resolve()
        if track_root is not None and resolved_target.is_relative_to(track_root):
            continue
        if not is_workflow_path(method_root, target, cwd=cwd):
            rel = relative_display(method_root, target, cwd=cwd)
            return hook_utils.deny_pre_tool_use(DENY_REASON.format(rel=rel))
    return None


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return 0
    if not isinstance(event, dict):
        return 0
    ev_name = event.get("hook_event_name")
    if ev_name and ev_name != "PreToolUse":
        return 0
    output = on_pre_tool_use(event)
    if output is not None:
        json.dump(output, sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
