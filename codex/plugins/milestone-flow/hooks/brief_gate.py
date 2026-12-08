#!/usr/bin/env python3
"""Require a brief before a milestone-flow project's first source file."""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

SOURCE = {".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".go",
          ".rs", ".c", ".h", ".cc", ".cpp", ".hpp", ".java", ".kt",
          ".swift", ".rb", ".php", ".cs", ".lua", ".sh", ".bash",
          ".fish", ".zsh", ".ets", ".dart", ".scala", ".ex", ".exs",
          ".vue", ".svelte"}
SKIP = {".git", ".agent", ".agents", ".codex", ".claude", ".venv", "venv", "node_modules", "__pycache__",
        "build", "dist", "target", ".cache"}
ADD = re.compile(r"^\*\*\* Add File: (.+)$", re.M)


def project(cwd: Path) -> Path | None:
    for root in (cwd, *cwd.parents):
        if (root / "ROADMAP.md").is_file() and (root / ".agent/milestones").is_dir():
            return root
    return None


def has_source(root: Path) -> bool:
    for folder, dirs, files in os.walk(root):
        dirs[:] = [name for name in dirs if name not in SKIP]
        if any(Path(name).suffix.lower() in SOURCE for name in files):
            return True
    return False


def new_source_paths(event: dict, cwd: Path) -> list[Path]:
    inp = event.get("tool_input") or {}
    if not isinstance(inp, dict):
        return []
    tool = event.get("tool_name")
    if tool == "apply_patch":
        return [(cwd / path).resolve() for path in ADD.findall(inp.get("command", ""))
                if Path(path).suffix.lower() in SOURCE]
    if tool in ("Write", "Edit"):
        raw = inp.get("file_path")
        if raw and Path(raw).suffix.lower() in SOURCE and not (cwd / raw).exists():
            return [(cwd / raw).resolve()]
    return []


def reason(event: dict) -> str | None:
    cwd = Path(event.get("cwd") or os.getcwd()).resolve()
    root = project(cwd)
    if root is None or os.getenv("MILESTONE_FLOW_NO_BRIEF") or (root / ".no-brief").exists():
        return None
    paths = new_source_paths(event, cwd)
    if not paths:
        return None
    if any((root / "briefs").glob("*.md")) or has_source(root):
        return None
    for path in paths:
        try:
            rel = path.relative_to(root)
        except ValueError:
            continue
        if not SKIP.intersection(rel.parts[:-1]):
            return ("This milestone-flow project has no source or brief yet. "
                    "Write a short briefs/<slug>.md with the target, constraints, "
                    "evidence, and first check before creating the first source file. "
                    "For a throwaway project, add .no-brief at the project root.")
    return None


def main() -> int:
    try:
        event = json.load(sys.stdin)
        why = reason(event)
    except (OSError, ValueError, TypeError):
        return 0
    if why:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "deny",
            "permissionDecisionReason": why}}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
