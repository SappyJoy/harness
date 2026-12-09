# plugins/milestone-flow/

Core Codex workflow plugin: project layout contract, milestone execution, stacked review gates, 3-lens parallel deep review, zero-`PostToolUse` deterministic guards, and CLI helpers.

## Entry points

- `skills/` — 9 skills (`layout`, `milestone`, `gate`, `roadmap`, `inbox`, `notes`, `think`, `track`, `wrap`); shared contract in `references/layout.md`; bundled helpers in `skills/gate/demo.sh`, `skills/notes/check_notes.py`, and `skills/think/page.py`
- `hooks/hooks.json` — zero-`PostToolUse` hooks: `inbox_watch.py` (`SessionStart`, `UserPromptSubmit`), `compaction_guard.py` (`PostCompact`, `SessionStart` `matcher: "^compact$"`), `brief_gate.py` + `orchestrator_guard.py` (`PreToolUse` `^apply_patch$`), and `command_guard.py` (`PreToolUse` `^Bash$`); shared detection in `hooks/hook_utils.py`
- `scripts/deep_review.py` — zero-token `prepare` (noise-filtered bounded `-U6` chunks `<=350L`/`<=4` files/chunk + per-lens prompts for `logic_state_edge_cases`, `live_env_io_integration`, `invariants_security_verification`) and deterministic `dedupe` for 3 parallel read-only `milestone-reviewer` subagents
- `scripts/suites.py` — runs full test suites and records passing `HEAD` for `command_guard.py`
- `scripts/job_wait.py`, `scripts/machine_lock.py`, `scripts/skill_queue.py`, `scripts/inbox_cap.py` — background wait, `heavy` lease inspection, cross-repo skill queue, and inbox size cap

## Tests & traps

- Test command: `python3 -m unittest discover -s tests -v` and `make check`
- Keep `hooks/` and `scripts/` Python 3 stdlib only, with no imports outside `plugins/milestone-flow/`
- Never add `PostToolUse` hooks to `hooks/hooks.json` (`check_package.py` rejects it) and never emit `hookSpecificOutput` from `PostCompact`
- Keep every local Markdown link in `skills/*/SKILL.md` inside `plugins/milestone-flow/`
