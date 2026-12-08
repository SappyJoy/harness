# Claude Code toolkit

**Status:** Older snapshot (Nov 10, 2026; `agy/` is the active mainline).

Claude Code plugins exposed through both the repository root `.claude-plugin/marketplace.json` and `claude/.claude-plugin/marketplace.json`.

## Plugins

- `milestone-flow` — roadmaps, autonomous milestone runner, review gates, and Inbox steering
- `fleet` — template machine inventory (`fleet.toml.example` -> `~/.config/fleet/fleet.toml`), `fleet.py status`, and copy guard
- `mason-lsp` — LSP integration backed by nvim Mason language servers

## Install & check

From the repository root (or via a GitHub URL):

```sh
claude plugin marketplace add .
claude plugin install milestone-flow@harness
claude plugin install fleet@harness
claude plugin install mason-lsp@harness
```

Run validation and tests from `claude/`:

```sh
make check
```
