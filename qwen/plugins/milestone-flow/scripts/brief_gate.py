#!/usr/bin/env python3
"""PreToolUse hook: in a project with no source code yet, refuse the first source file
until a brief (`briefs/*.md`, from /milestone-flow:think) exists.

Silent (exit 0, no output) unless it refuses. Python standard library only.
Way past: env MILESTONE_FLOW_NO_BRIEF=1, or an empty file `.no-brief` in the project root.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

SOURCE = {
    ".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".go", ".rs", ".c", ".h",
    ".cc", ".cpp", ".hpp", ".java", ".kt", ".swift", ".rb", ".php", ".cs", ".lua",
    ".sh", ".bash", ".fish", ".zsh", ".ets", ".dart", ".scala", ".ex", ".exs", ".vue",
    ".svelte",
}
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".claude", ".qwen", ".agent",
             "build", "dist", "target", ".cache"}
EDIT_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit", "write_file", "edit", "notebook_edit"}

MESSAGE = (
    "This project has no source code and no brief yet. Run /milestone-flow:think "
    "<problem> first; it writes briefs/<slug>.md. For a throwaway project, say so: "
    "touch .no-brief in the project root (or set MILESTONE_FLOW_NO_BRIEF=1)."
)


def is_source(path):
    return Path(path).suffix.lower() in SOURCE


def project_root(cwd):
    r = subprocess.run(["git", "-C", cwd, "rev-parse", "--show-toplevel"],
                       capture_output=True, text=True)
    return Path(r.stdout.strip()) if r.returncode == 0 else None


def has_source(root):
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        if any(is_source(f) for f in files):
            return True
    return False


def should_block(root, file_path):
    """True when file_path is a new source file in a project with no code and no brief."""
    if os.environ.get("MILESTONE_FLOW_NO_BRIEF") or (root / ".no-brief").exists():
        return False
    if not is_source(file_path):
        return False
    try:
        inside = Path(file_path).resolve().relative_to(root.resolve())
    except ValueError:
        return False
    if SKIP_DIRS.intersection(inside.parts[:-1]):
        return False  # has_source() skips these folders too, so such a file would never count
    if (root / "briefs").is_dir() and any((root / "briefs").glob("*.md")):
        return False
    return not has_source(root)


def main():
    data = json.load(sys.stdin)
    if data.get("tool_name") not in EDIT_TOOLS:
        return
    inp = data.get("tool_input", {})
    path = inp.get("file_path") or inp.get("notebook_path")
    cwd = data.get("cwd") or os.getcwd()
    if not path:
        return
    root = project_root(cwd)
    if root and should_block(root, path):
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": MESSAGE}}))


if __name__ == "__main__":
    main()
