# Codex toolkit

**Status:** Older snapshot (Nov 24, 2026; `agy/` is the active mainline).

Codex plugins, user guidance (`config/preferences.md`), and named agent configs (`config/agents/*.toml`).

## Plugins

- `milestone-flow` — roadmaps, milestones, Inbox steering, review gates, and project notes
- `fleet` — template machine inventory (`fleet.toml.example` -> `~/.config/fleet/fleet.toml`), `fleet.py status`, `heavy_hint.py`, and copy guard
- `coding-principles` — concise coding rules supplied at session start
- `mason-lsp` — one-shot symbol lookups through language servers installed by nvim Mason

## Install & check

```sh
make install    # registers local Codex marketplace, installs plugins, updates ~/.codex/AGENTS.md & agents/
make check      # runs package checks and offline unit tests
make test-full  # also runs fleet loopback SSH/HTTP tests
```
