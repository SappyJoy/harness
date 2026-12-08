"""Which mason-lsp levers are on: each has a default here, and an environment variable
(`MASON_LSP_<NAME>`, set in a settings file's `env`) turns it on (1) or off (0)."""

from __future__ import annotations

import os

DEFAULTS = {
    "NOTE": True,  # what the project's languages are and when LSP beats grep, at session and subagent start
    "AFTER_EDIT": False,  # type errors an edit introduced, after Bash, Edit and Write
}
OFF = {"0", "false", "off", "no", ""}


def on(name: str) -> bool:
    value = os.environ.get(f"MASON_LSP_{name}")
    if value is None:
        return DEFAULTS[name]
    return value.strip().lower() not in OFF
