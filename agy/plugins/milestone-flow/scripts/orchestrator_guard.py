#!/usr/bin/env python3
"""PreToolUse hook: keep milestone-flow top-level orchestrators from editing code inline.

In a milestone-flow project (`ROADMAP.md` + `.agent/milestones/`), top-level
orchestrator chats may edit workflow/map docs directly (`ROADMAP.md`, `INBOX.md`,
`REVIEW.md`, `.no-brief`, `.agent/**`, `briefs/**`, `notes/**`, `book/**`, and
`AGENTS.md`/`GEMINI.md`/`CLAUDE.md` maps), while all code, config, test, and
product files belong to a delegated native `self` subagent.

Subagents (detected race-free via native `rootConversationId` in `hook_utils.is_subagent`)
and non-milestone-flow repos pass through silently. Escape hatches:
`MILESTONE_FLOW_ALLOW_INLINE_EDIT=1` or `MILESTONE_FLOW_ORCHESTRATOR_GUARD=off`.
"""

from __future__ import annotations

from collections.abc import Mapping
import json
import os
from pathlib import Path
import sys
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import hook_utils  # noqa: E402

EDIT_TOOLS = {"write_file", "edit_file"}
ALLOWED_ROOT_FILES = {"ROADMAP.md", "INBOX.md", "REVIEW.md", ".no-brief"}
ALLOWED_DIRS = {".agent", "briefs", "notes", "book"}
ALLOWED_MAP_NAMES = {"AGENTS.md", "GEMINI.md", "CLAUDE.md"}

MODE_ENV = "MILESTONE_FLOW_ORCHESTRATOR_GUARD"
BYPASS_ENV = "MILESTONE_FLOW_ALLOW_INLINE_EDIT"

DENY_REASON = (
    "Blocked by milestone-flow orchestrator guard: main chat must not edit non-workflow "
    "file `{rel}` inline. Delegate code, config, test, and product edits to a native `self` "
    'subagent via `invoke_subagent(TypeName="self", ...)` (subagents can edit all files). '
    "Direct main-chat edits are allowed only for workflow docs (ROADMAP.md, INBOX.md, "
    "REVIEW.md, .agent/, briefs/, notes/, book/, and AGENTS.md/GEMINI.md/CLAUDE.md maps)."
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


def on_pre_tool_use(
    event: Mapping[str, Any],
    root: Path,
    *,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any] | None:
    source_env = os.environ if env is None else env
    if not is_guard_enabled(source_env) or not hook_utils.uses_method(root):
        return None
    tool_call = event.get("toolCall") or {}
    if not isinstance(tool_call, Mapping) or tool_call.get("name") not in EDIT_TOOLS:
        return None
    if hook_utils.is_subagent(event, env=source_env):
        return None

    args = tool_call.get("args") or {}
    if not isinstance(args, Mapping):
        return None
    target = args.get("Path") or args.get("path") or ""
    if not isinstance(target, str) or not target.strip():
        return None

    cwd_raw = event.get("cwd")
    cwd = Path(str(cwd_raw)) if cwd_raw else root
    if is_workflow_path(root, target, cwd=cwd):
        return None

    rel = relative_display(root, target, cwd=cwd)
    return {"decision": "deny", "reason": DENY_REASON.format(rel=rel)}


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return 0
    if not isinstance(event, dict):
        return 0
    if event.get("hookEventName") and event.get("hookEventName") != "PreToolUse":
        return 0
    ws = event.get("workspacePaths") or []
    base = event.get("cwd") or (ws[0] if ws else ".")
    output = on_pre_tool_use(event, hook_utils.project_root(Path(base)))
    if output is not None:
        json.dump(output, sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
