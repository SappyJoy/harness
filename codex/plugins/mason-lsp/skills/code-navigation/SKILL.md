---
name: code-navigation
description: Use nvim Mason language servers for exact definitions, references, hover, and callers when code search cannot distinguish symbols reliably.
---

# Code navigation

Use `rg` for text and file search. For a common symbol, a rename, or a call
path where same-name text matches are ambiguous, query the project's language
server. Set `PLUGIN_ROOT` to the installed `mason-lsp` plugin directory (the
parent of `skills/`) or use its absolute path directly.

```sh
python3 ${PLUGIN_ROOT}/scripts/lsp.py definition path/to/file.py LINE COLUMN
python3 ${PLUGIN_ROOT}/scripts/lsp.py references path/to/file.py LINE COLUMN
python3 ${PLUGIN_ROOT}/scripts/lsp.py hover path/to/file.py LINE COLUMN
python3 ${PLUGIN_ROOT}/scripts/lsp.py callers path/to/file.py LINE COLUMN
```

Lines and columns are one-based. The helper starts the server from nvim Mason
or `PATH`, opens the file, asks one question, and exits. It supports Python,
JavaScript and TypeScript, C and C++, Go, Rust, Lua, and shell. If a server is
missing, suggest its Mason package from `servers.json`. For project-wide
references, repeat the lookup if the first result appears incomplete while the
server indexes. Keep the project's Python environment at `.venv` and install
JavaScript dependencies before expecting imports to resolve.

Trusted local hooks survey available servers at session start and suggest
symbol search after the first suitable grep. Set `MASON_LSP_NOTE=0` to silence
the survey or `MASON_LSP_AFTER_EDIT=1` to compare Python and TypeScript errors
against HEAD after edits. The type-check hook is off by default.
