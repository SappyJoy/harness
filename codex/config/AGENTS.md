# config/

User-level Codex guidance and custom agent definitions installed into `$CODEX_HOME` by `scripts/install_preferences.py` (via `make install`).

## Files

- `preferences.md` — personal Git workflow, HTML page delivery, and workstation-tip guidance spliced into `$CODEX_HOME/AGENTS.md` between `<!-- harness-codex toolkit start -->` and `<!-- harness-codex toolkit end -->`
- `agents/milestone-runner.toml` — builds and verifies one assigned milestone in its checkout
- `agents/milestone-reviewer.toml` — fresh-context read-only code review (single-pass `main...<commit>` for non-gates or 3-lens parallel `deep_review.py` slices for `🚦` gates and audits)
- `agents/milestone-evaluator.toml` — plans and independently runs observable result checks without editing files or Git state
- `agents/think-context.toml` — inspects prior decisions, milestones, notes, and code for think-first briefs (read-only)
- `agents/think-research.toml` — checks primary sources and compares options for think-first briefs (read-only)

## Traps

- Every `agents/*.toml` file must start with `# Managed by harness-codex toolkit.` on line 1; `install_preferences.py` refuses to overwrite existing files (or symlinks) without that header
- If `$CODEX_HOME/AGENTS.override.md` exists and is non-empty, Codex gives it precedence over the managed block in `$CODEX_HOME/AGENTS.md`
- Run `make install` (or `python3 scripts/install_preferences.py`) and start a new Codex session to pick up edits here; verify packaging with `make check`
