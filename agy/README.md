# Antigravity (`agy`) toolkit

**Status:** Active / current (Dec 6, 2026).

Native plugins, rules, skills, subagents, hooks, and MCP config for Antigravity CLI (`agy`).

## Plugins

| Plugin | Provides |
|---|---|
| `preferences` | Global rules (`rules/AGENTS.md`): coding principles, git workflow, static report rules, workstation tips |
| `fleet` | Template machine inventory (`fleet.toml.example` -> `~/.config/fleet/fleet.toml`), `SessionStart` routing note, `PreToolUse` file-copy guard, `fleet.py` status/LAN CLI |
| `milestone-flow` | 10 workflow skills (`layout`, `milestone`, `gate`, `roadmap`, `inbox`, `book`, `notes`, `think`, `track`, `wrap`), 4 read-only subagents, hooks, and helper scripts |
| `playwright` | `@playwright/mcp` stdio MCP server for browser inspection and review screenshots |

## Install & check

```sh
make install   # installs plugins into ~/.gemini/config/plugins/ + statusline script
make check     # runs agy plugin validate --strict + unit tests
```
