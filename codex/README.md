# Codex toolkit

**Status:** Active / current (Dec 9, 2026, alongside `agy/`).

Codex CLI (`0.172.0`) plugins (4 plugins, 12 skills), user guidance (`config/preferences.md`), and 5 managed custom agents (`config/agents/*.toml`: `milestone-runner`, `milestone-reviewer`, `milestone-evaluator`, `think-context`, `think-research`).

## Plugins

| Plugin | Provides |
|---|---|
| `milestone-flow` | 9 workflow skills (`layout`, `milestone`, `gate`, `roadmap`, `inbox`, `notes`, `think`, `track`, `wrap`; `guide` and `tour` retired), stacked `🚦` gates (`After:` proceeds; only `Wait-for:` waits), zero-`PostToolUse` hooks (`inbox_watch.py`, `compaction_guard.py`, `brief_gate.py`, `orchestrator_guard.py`, `command_guard.py`), 3-lens parallel gate/audit review (`deep_review.py`), plus `suites.py`, `job_wait.py`, `machine_lock.py`, `skill_queue.py`, and `inbox_cap.py` |
| `fleet` | Template machine inventory (`fleet.toml.example` -> `~/.config/fleet/fleet.toml`), `fleet.py status`, `heavy_hint.py`, filtered `SubagentStart` hooks (skipping read-only/research/review agents), and copy guard |
| `coding-principles` | Concise coding rules supplied at session start |
| `mason-lsp` | One-shot symbol lookups and opt-in diagnostics through language servers installed by nvim Mason |

Codex intentionally keeps its dynamic executor/reviewer model & reasoning-effort table (`gpt-6.2-sol` / `gpt-6.2-astra`) and omits Project Book (`book/`), `smart`/`cost` profile toggling, and Playwright MCP (available in `agy/`).

## Install & check

```sh
make install    # registers local Codex marketplace, installs 4 plugins, updates ~/.codex/AGENTS.md & 5 managed agents
make check      # runs package checks and offline unit tests
make test-full  # also runs fleet loopback SSH/HTTP tests
```

Open a new Codex session after `make install` and run `/hooks` if Codex flags updated hook definitions for approval.
