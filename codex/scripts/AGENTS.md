# scripts/

Packaging validation, local Codex installation, and git hook refresh scripts for this repository.

## Entry points

- `check_package.py` — `check(root=ROOT)` and CLI (`python3 scripts/check_package.py`); validates `.agents/plugins/marketplace.json`, `.codex-plugin/plugin.json`, `skills/*/SKILL.md` frontmatter and intra-plugin links, `hooks/hooks.json` supported Codex `0.172.0` events + zero-`PostToolUse` on `milestone-flow` + `${PLUGIN_ROOT}/...` syntax/paths, `install.sh` plugin list sync, and `config/agents/*.toml` managed headers/fields
- `install.sh` — `make install` target; registers the local marketplace, adds all 4 plugins in `harness-codex`, runs `install_preferences.py`, wires `hooks/post-merge` when absent, and prints a `/hooks` refresh reminder
- `install_preferences.py` — `install(codex_home)` (returns installed agent names) and CLI (uses `CODEX_HOME` or `~/.codex`); atomically updates the managed block in `$CODEX_HOME/AGENTS.md` and installs managed `config/agents/*.toml`
- `hooks/post-merge` — copied to `.git/hooks/post-merge`; re-runs `codex/scripts/install.sh` on merges to `main` (identified by the `# harness-codex-toolkit refresh` marker)

## Tests & traps

- Test command: `python3 -m unittest tests/test_package.py -v` and `make check`
- Keep `scripts/` standard-library Python + POSIX `sh` only (no imports from `plugins/` or third-party packages)
- When adding or renaming a plugin in `.agents/plugins/marketplace.json`, update the plugin loop in `install.sh` to match (`check_package.py` fails on drift)
- `install_preferences.py` skips `AGENTS.md` if toolkit markers are duplicated or malformed, and skips any agent TOML lacking the `# Managed by harness-codex toolkit.` first line
