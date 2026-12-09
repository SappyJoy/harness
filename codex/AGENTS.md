# Codex toolkit

Codex CLI (`0.172.0`) plugins, workflow skills, hooks, and custom agents. The primary plugin is `plugins/milestone-flow/`; its skills define the project file format. Run `make check` after changing skill text, hooks, or scripts.

## Map

- `.agents/plugins/marketplace.json` — local `harness-codex` marketplace catalog registering the 4 plugins (12 skills) under `plugins/`
- `plugins/` — self-contained Codex plugin bundles (`milestone-flow`, `fleet`, `coding-principles`, `mason-lsp`); each declares `.codex-plugin/plugin.json`, `skills/*/SKILL.md`, and `hooks/hooks.json` (see `plugins/milestone-flow/AGENTS.md`; `fleet` filters `SubagentStart` to skip read-only/research/review agents)
- `config/` — user-level `preferences.md` (managed block for `$CODEX_HOME/AGENTS.md`) and 5 managed custom agent TOMLs under `config/agents/` (see `config/AGENTS.md`)
- `scripts/` — marketplace/hook/agent validator (`check_package.py`), local installer (`install.sh`, `install_preferences.py`), and git `hooks/post-merge` refresh helper (see `scripts/AGENTS.md`)
- `tests/` — offline `unittest` suites covering packaging, hooks, guards, `deep_review.py`, skills, and helpers; plugin-specific tests also live in `plugins/*/tests/`

## Commands

- `make check` — run offline test suites (`tests/`, plugin unit tests) plus `python3 scripts/check_package.py`
- `make test-full` — run `make check` plus `plugins/fleet/tests` loopback fixtures
- `make install` — register the local marketplace, add all 4 plugins, install user `AGENTS.md` guidance + 5 managed agents, and wire `.git/hooks/post-merge`
