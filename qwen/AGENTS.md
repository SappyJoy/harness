# Qwen Code toolkit

Qwen Code plugins (`milestone-flow`, `fleet`, `mason-lsp`) with local validation and unit tests.

## Map

| To change… | Open |
|---|---|
| roadmap, milestones, review gates, Inbox, notes, think, track, wrap | `plugins/milestone-flow/` |
| machine list template (`fleet.toml.example`), session-start fleet note, copy guard, `fleet status` | `plugins/fleet/` |
| Mason LSP integration | `plugins/mason-lsp/` |

## Commands

- `make check` — JSON validation + unit tests
- `make install` — register this directory with `qwen extensions sources add` and install plugins
