"""Where the hooks keep small state files, and reading and writing them without ever
failing a hook: a state folder that can't be written only costs the state."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any


def folder(name: str) -> Path:
    """The plugin's data folder, or the temp dir, plus `name`."""
    return Path(os.environ.get("CLAUDE_PLUGIN_DATA") or tempfile.gettempdir()) / name


def safe_name(text: str) -> str:
    return "".join(c for c in text if c.isalnum() or c in "-_") or "none"


def read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def write_json(path: Path, value: Any) -> bool:
    """Write atomically; False when the folder can't be written."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
        with os.fdopen(fd, "w") as f:
            json.dump(value, f)
        os.replace(tmp, path)
        return True
    except OSError:
        return False
