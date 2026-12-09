# Multi-Harness Coding Agent Toolkit

A multi-harness collection of plugins, workflow skills, hooks, and a Linux GPU/RAM job lock (`heavy`) for **Antigravity (`agy`)**, **Codex**, **Qwen Code**, and **Claude Code**.

## What is inside & snapshot freshness

| Directory | Harness | Snapshot date | Status | Included plugins |
|---|---|---|---|---|
| `agy/` | Antigravity CLI (`agy`) | **Dec 6, 2026** | **Active / current** | `milestone-flow`, `fleet` (template), `preferences`, `playwright` |
| `codex/` | OpenAI Codex CLI (`codex`) | **Dec 9, 2026** | **Active / current** | `milestone-flow`, `fleet` (template), `coding-principles`, `mason-lsp` |
| `qwen/` | Qwen Code (`qwen`) | Nov 18, 2026 | Older snapshot | `milestone-flow`, `fleet` (template), `mason-lsp` |
| `claude/` | Claude Code (`claude`) | Nov 10, 2026 | Older snapshot | `milestone-flow`, `fleet` (template), `mason-lsp` |
| `heavy/` | Standalone Linux CLI | Current | Active | `heavy` (`systemd-run` cgroup v2 RAM cap + FIFO GPU/RAM queue lock) |

> **`agy/` and `codex/` are the actively maintained versions.** `codex/` (Dec 9, 2026: 4 plugins / 12 skills, 5 managed agents including `milestone-reviewer`, zero-`PostToolUse` deterministic guards, 3-lens parallel `deep_review.py` gate review, and retired `guide`/`tour`) tracks core `milestone-flow` parity with `agy/` (Dec 6, 2026) while keeping Codex's dynamic model/effort table and intentionally omitting Project Book (`book/`), `smart`/`cost` profile toggling, and Playwright MCP. `qwen/` and `claude/` are working November snapshots shipped as-is for colleagues using those harnesses; all four pass isolated-`HOME` Linux validation and unit tests.

## Plugins included

- **`milestone-flow`** — Lightweight file-driven project workflow (`ROADMAP.md`, `INBOX.md`, `REVIEW.md`, `.agent/milestones/`): autonomous milestone execution, fresh-context code review & acceptance-check gates, think-first briefs, optional notes / Project Book, and Inbox steering.
- **`fleet` (template)** — Multi-machine inventory (`~/.config/fleet/fleet.toml` or `FLEET_LIST`): `SessionStart` machine summary, `fleet.py status` (live GPU/RAM/disk/LAN service status), dynamic-IP LAN SSH discovery by host key, and a `PreToolUse` guard blocking file copies over command-only jump hosts. Works out of the box when unconfigured (no errors or crashes).
- **`preferences` / `coding-principles`** — Concise coding, git-workflow, and verification rules.
- **`playwright`** (`agy/`) — `@playwright/mcp` stdio MCP configuration for browser verification and screenshots.
- **`mason-lsp`** (`codex/`, `claude/`, `qwen/`) — Code intelligence using language servers already installed by Neovim's Mason.

## Quickstart (Linux)

Clone the repository once:

```sh
git clone https://github.com/SappyJoy/harness.git
cd harness
```

### 1. Antigravity (`agy` — active, Dec 6)

```sh
make -C agy install
```

Validates and installs `preferences`, `fleet`, `milestone-flow`, and `playwright` into `~/.gemini/config/plugins/` (plus the CLI status line script).

### 2. Codex (`codex` — active, Dec 9)

This repository exposes a root `.agents/plugins/marketplace.json` (`harness-codex`):

```sh
codex plugin marketplace add .
codex plugin add milestone-flow@harness-codex
codex plugin add fleet@harness-codex
codex plugin add coding-principles@harness-codex
codex plugin add mason-lsp@harness-codex
python3 codex/scripts/install_preferences.py
```

Or run `make -C codex install` from the checkout to install all 4 plugins (12 skills), user `AGENTS.md` guidance, and 5 managed custom agents (`milestone-runner`, `milestone-reviewer`, `milestone-evaluator`, `think-context`, `think-research`). Open a new Codex session and run `/hooks` if Codex flags updated hook definitions.

### 3. Claude Code (`claude` — Nov 10 snapshot)

This repository exposes a root `.claude-plugin/marketplace.json` (`harness`), so you can install either from a local clone or directly by GitHub URL:

```sh
claude plugin marketplace add .
claude plugin install milestone-flow@harness
claude plugin install fleet@harness
claude plugin install mason-lsp@harness
```

### 4. Qwen Code (`qwen` — Nov 18 snapshot)

Register the `qwen/` subdirectory as a local extension source and install:

```sh
qwen extensions sources add ./qwen
make -C qwen install
```

### 5. `heavy` (Linux GPU & RAM job lock)

```sh
sh heavy/install.sh
heavy --help
```

Installs `heavy` to `~/.local/bin/heavy`. Requires Linux with `systemd-run --user --scope`, cgroup v2 memory controller, and `flock` (plus optional `nvidia-smi` for `-g`).

## Configure `fleet` (optional)

No personal machines or IPs ship in this repository. When unconfigured, `fleet.py status` prints setup steps and exits 0, `SessionStart` emits a short setup hint, and the copy guard fails open.

To enable multi-machine routing and live status:

```sh
mkdir -p ~/.config/fleet
cp agy/plugins/fleet/fleet.toml.example ~/.config/fleet/fleet.toml
# Edit ~/.config/fleet/fleet.toml with your hostnames and SSH aliases
python3 agy/plugins/fleet/scripts/fleet.py status
```

You can also point `FLEET_LIST=/path/to/fleet.toml` at a custom config file.

## Verify locally

```sh
make check
```

Runs generic repository hygiene checks and the full Python unit test suites for `heavy/`, `agy/`, `codex/`, `claude/`, and `qwen/`.

### Platform notes

- Tested on Linux. `heavy` requires Linux `systemd-run --user --scope` and cgroup v2; `job_wait.py` and `machine_lock.py` read `/proc/*` on Linux.

## License

MIT License — see [LICENSE](LICENSE).
