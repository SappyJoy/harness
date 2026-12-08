# Antigravity toolkit

Native Antigravity (`agy`) plugins, rules, skills, subagents, hooks, and MCP config.

## Map

| To change… | Open |
|---|---|
| global coding, git, static report, and tips rules | `plugins/preferences/rules/AGENTS.md` |
| machine list template (`fleet.toml.example`), session-start fleet note, copy guard, `fleet status` | `plugins/fleet/` |
| roadmap, milestones, review gates & bounded 3-slice deep gate review (`deep_review_workflow.py` + `deep_review.py`), native `self` delegation & orchestrator edit guard, `PreToolUse(run_command)` guard (`command_guard.py`), `PreInvocation` compaction guard (`compaction_guard.py`), Project Book (`book/` + `check_book.py`), `.agent/project.toml` manifest, Inbox, notes, `/think`, track, wrap, local telemetry (`telemetry.py`), trace miner (`trace_miner.py`), replay bench (`replay_bench.py`), `skill_queue.py`, `model_profile.py`, `agy_auth.py` | `plugins/milestone-flow/` |
| Playwright MCP browser server | `plugins/playwright/mcp_config.json` |
| local installation into `~/.gemini/config/plugins/` | `scripts/install.sh`, `tests/test_install.py` |

## Commands

- `make check` — `agy plugin validate --strict` on all plugins + all unit tests
- `make validate` — validate plugin manifests, skills, agents, rules, hooks, and MCP configs
- `make test` — run unit test suites
- `make install` — install/refresh all plugins for Antigravity sessions
