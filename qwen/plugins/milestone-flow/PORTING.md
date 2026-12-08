# Porting notes (Claude toolkit → qwen-preview → Qwen Code 0.x)

Ported from `~/src/personal/harness/qwen-preview/toolkit` `plugins/milestone-flow`
(v0.17.0-qwen.1, itself ported from the Claude toolkit's v0.17.0), 2026-11-17, M1.
The unit tests pass. What changed for the stable build (verified in 0.27.4), and
what waits.

## Kept for compatibility

- `.claude-plugin/` manifest dir and `${CLAUDE_PLUGIN_ROOT}`: 0.x installs
  Claude-format plugins by converting them (manifest, agents, skills, hooks, MCP);
  the plugin root is substituted in hook commands at load and in .md files at
  install, and set as an env for hook commands. `CLAUDE_PROJECT_DIR` is set too.
- `~/.cache/claude-board/` and `~/.cache/claude-usage/` paths: optional local editor
  board reads them; Qwen data feeds the same board.
- `hooks/hooks.json` structure and the classic events (PreToolUse, PostToolUse,
  Stop, SubagentStart/Stop, SessionStart/End, UserPromptSubmit, PermissionRequest,
  PostToolUseFailure): all present, with exit-code-2 blocking and `async`.
- Inbox notes signed `(Qwen, <date>)`; maps are `AGENTS.md` (`docs(agents)`).

## Adapted

- **Hook commands** are single shell strings: 0.x ignores Claude's `args` arrays.
  Guard hooks end in `|| exit 2` — a crash exits 2, which blocks, keeping the
  fail-closed guarantee (`onFailure: "block"` has no 0.x equivalent; a plain hook
  failure fails open).
- **Matchers** use native tool ids (`write_file|edit|notebook_edit`,
  `ask_user_question`) and plain agent names (`runner$`, `evaluator$` — 0.x names
  extension agents by their declared name; the qualified spelling still matches).
  No Notification hook: 0.x notifies `permission_prompt`/`idle_prompt`/
  `auth_success`, already covered by the PermissionRequest and Stop hooks.
- **Skill paths**: `${CLAUDE_PLUGIN_ROOT}/scripts/…` (was `${QWEN_SKILL_DIR}`):
  0.x expands no skill-dir variable in skill text; the plugin root is substituted
  at install.
- **Agents**: `model: inherit` (one model, qwen4-max); no `effort` and no `skills`
  frontmatter — 0.x drops both fields, so the runner inherits the session's effort
  and loads its two skills through the Skill tool at start. The milestone skill's
  Pick line drops the effort column. `tools:` keep Claude names: the converter maps
  them (Bash→Shell, Read→ReadFile, WebSearch→web_search, …).
- **Accounts and transcripts**: `~/.qwen` only (`~/.qwen-preview` is another
  product, not an account). Main transcripts: `projects/<hash>/chats/<id>.jsonl`;
  subagents: `projects/<hash>/subagents/<session>/agent-<id>.jsonl` with
  `.meta.json` (`agentType: "runner"`); titles: `.title.json` sidecars
  (`displayName`); live sessions: `.runtime.json` (pid, hostname, work_dir).
  Entries carry `message.parts` (text / thought / functionCall / functionResponse),
  `provenance`, ISO timestamps; usage is `usageMetadata` on assistant entries
  (`promptTokenCount` includes the cached part, `candidatesTokenCount` includes
  thoughts), deduped by `uuid`; compaction is a `chat_compression` system entry.
- **board.py / land.py**: no `agents --json` / `stop` CLI in 0.x — both scan the
  runtime sidecars (a pid alive on this host). The board's "answer" comes from
  waits.py's open permission/question waits; "working" from a transcript touched
  within 120 s. land.py never stops a session: a live holder blocks the landing
  until the user closes it.
- **ceiling.py**: 0.x PostToolUse events carry `agent_id` but no `agent_type` —
  the hook reads the sidecar's `.meta.json` to name the runner; the fast path
  skips events without an `agent_id`.
- **inbox_watch.py**: a runner's PostToolUse events (no `agent_type`) are told
  apart by the marker its SubagentStart wrote.
- **refusals.py / waits.py**: tool results are `tool_result` entries with
  `functionResponse` parts (an `error` key marks a refusal); the safeguard text
  still counts; the hint is `qwen --approval-mode default`. Headless exclusion
  keys on `QWEN_CODE_ENTRYPOINT=sdk-*` (and the Claude env, kept).
- **track**: an Agent call with `isolation: "worktree"` names its worktree
  `agent-<id>`; board.tracks() counts any worktree with a TRACK.md (and the
  `track-*` names of the future full port).
- **ceiling.py budgets**: the qwen4-max budget starts at the old Sonnet numbers;
  recalibrate with `--measure` once runners have run here. Subagent transcript
  entries may carry no top-level `model`; the ceiling's fallback family covers it.
- **Install refresh**: `qwen extensions update` does not refresh a Claude-origin
  local extension ("already up to date" even after a version bump); `make update`
  is an uninstall/install cycle. The install syntax is `<marketplace-path>:<plugin>`
  (not the source alias), with `--consent` for non-interactive runs.

## Deferred (not in this build)

- **Background sessions**: no `--bg`, `attach`, `agents`, `stop`, `rm` CLI. The
  `track` skill is a stub (a background Agent with `isolation: "worktree"`
  explores and writes TRACK.md); full Take/Drop and `start_track.py` wait.
- **`SubagentHandback` tool**: absent. The PreToolUse hand-back entries never
  fire (kept for the other builds); the SubagentStop checks hold runner and
  evaluator reports — a block sends the subagent back to work (verified in the
  build).
- **Per-agent `effort` and `skills` frontmatter**: the build drops them; the
  orchestrator/implementer effort split of the preview waits for the fields.
- **Remote control**: `PushNotification` / `SendUserFile` absent; `tools/happy`
  and `tools/acp-proxy` not ported (the preview's bridge translates flags for
  `qwen-preview`; 0.x has its own ACP and headless surface). Gate reviews stay
  in REVIEW.md and the chat until the remote-control milestone.
- **Keybindings**: 0.x has no remap file — Enter submits, Shift+Enter/Ctrl+J
  newline, Ctrl+Y retries; the preview's Enter/Ctrl+Y swap stays unmirrored.
- **Notifications toggle**: no `enableNotifications` equivalent found.
- **Plan windows**: the Token Plan has no 5h/7d windows; nothing writes
  `claude-usage`, so the board's usage and the week's windows stay empty.
- **`open_stop.py` IDE port env** (`CLAUDE_CODE_SSE_PORT`): unverified against
  0.x's IDE integration.
- **`bench/skill-tests`** (paid sessions): not ported; skill-text changes here
  run the unit tests only.

## Verify after install

- The conversion loads skills, agents and hooks (`qwen extensions list`, the
  `/hooks` menu); `${CLAUDE_PLUGIN_ROOT}` substitution in skill text.
- A runner launch: `subagent_type: runner`, the meta's `agentType`, the ceiling
  hook firing from a PostToolUse without `agent_type`, the SubagentStop guard.
- The worktree command guard in an `enter_worktree` session (the skill keeps the
  plain-command discipline either way).
- `think-research`'s web tools (web_search/web_fetch are deferred in 0.x).