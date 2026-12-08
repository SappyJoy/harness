# milestone-flow

@README.md

The roadmap / milestone / gate / Inbox / notes flow, ported from the Claude
toolkit through the qwen-preview mirror to Qwen Code 0.x. What changed and what
waits: @PORTING.md. Skills are the product: their
text is what every session and runner reads, so keep it short and put a rule in
the one skill that needs it.

## Map

- `skills/layout` the file contract (table, ROADMAP.md, gates, milestone file,
  decisions, AGENTS.md maps, commits). Per-file rules live in the skill that writes
  the file: `inbox` (INBOX.md), `gate` (REVIEW.md, demos: `gate/demo.sh`), `notes`
  (`notes/`, `check_notes.py`), `milestone` (Worktree sessions; `land.py`), `track`
  (a stub until background sessions exist), `roadmap` (Start, Convert, Tidy, Maps,
  Decisions), `tour` (`open_stop.py`), `guide`. When the layout changes, change
  `layout` first.
- `agents/runner.md` one runner per milestone, `model: inherit` (one model,
  qwen4-max); 0.x has no per-agent effort, so the runner inherits the session's.
  The milestone skill picks who builds by weight (its table): hard milestones
  stay in the session. 0.x drops the `skills:` frontmatter, so the runner loads
  layout and milestone through the Skill tool at start.
- `agents/evaluator.md` a fresh read-only agent, twice per gate: at Start it plans
  each Result line's check; after the code review it runs them and marks each line
  pass, fail or not checked with the command it ran.
- `scripts/suites.py <full test command>` records HEAD as "full suites passed";
  `scripts/runner_stop.py` refuses a runner's `Status: merged|gate|ready` without a
  valid record, at most 3 times per runner; silent for anything else.
- `scripts/evaluator_stop.py` refuses a `pass` row whose Command cell is not a call
  in the evaluator's transcript, and a report with no result table; at most 3
  refusals. Both report checks also sit at PreToolUse `SubagentHandback` — inert in
  this build (no such tool); the SubagentStop path holds.
- `hooks/hooks.json` + `scripts/inbox_watch.py` tell Qwen which INBOX.md lines
  changed; `inbox_cap.py` keeps at most ten `(Qwen, <date>)` notes. Refusing hooks
  end their command in `|| exit 2` (a crash blocks; 0.x has no `onFailure`); the
  `Stop` one never does. Hook commands are single shell strings: 0.x ignores
  Claude's `args` arrays.
- `scripts/brief_gate.py` (PreToolUse on write_file/edit/notebook_edit): in a git
  project with no source file and no `briefs/*.md`, refuses a new source file; way
  past: `.no-brief` or `MILESTONE_FLOW_NO_BRIEF=1`.
- `scripts/ceiling.py` (PostToolUse, runner only) the runner's ceiling: new tokens
  or hours by model, `CEILINGS` in the script (qwen4-max starts at the old Sonnet
  budget; `--measure` recalibrates from past runners).
- `scripts/waits.py` (async hooks) logs waits for the user in
  `~/.cache/claude-board/waits/`; `board.py`, `week.py`, `growth.py`, `tokens.py`,
  `sessions.py`, `runner_status.py`, `start_cost.py`, `refusals.py`,
  `long_sessions.py`, `machine_lock.py` feed optional editor/status views — the cache
  paths stay `claude-board`/`claude-usage` so the existing board reads them.
  `board.py`'s live session list scans the chats' `.runtime.json` sidecars (0.x
  has no `agents --json` CLI); its "answer" rows come from waits.py's open waits.
- `scripts/land.py` lands `Ready-to-land` branches (rebase, fast-forward main,
  remove the worktree); a live session holding a worktree blocks the landing
  until the user closes it — 0.x can't stop another session. `skills/track` is a
  stub meanwhile (a background Agent with `isolation: "worktree"` writes TRACK.md).
- `skills/think` the interview before a plan; `think/page.py` serves a hard-choice
  page on 0.0.0.0, first free port in 10000-10100, never a hosted chat page.
- Tests: `python3 -m unittest discover -s plugins/milestone-flow/tests` (from the
  repo root). The paid `bench/skill-tests` of the Claude toolkit are not ported.

## Rules that bite

- The installed plugin is a copy under `~/.qwen/extensions/`: a change
  here reaches sessions only after a version bump in `.claude-plugin/plugin.json`
  and `make update` (an uninstall/install cycle — `qwen extensions update` does not
  refresh a Claude-origin local extension).
- The hook is silent outside a milestone-flow project (ROADMAP.md and
  `.agent/milestones/`), Python standard library only.
- The layout is a skill (`milestone-flow:layout`, not in the / menu): files in the
  plugin directory need permission to read.
- A gate's code review is a background general-purpose agent at the session's
  model and effort; no `code-review` skill, no phone push (PORTING.md).
- While a runner works the main session changes nothing in the tree; "inbox:"
  notes go into INBOX.md uncommitted.
- A gate doesn't stop the main line: the gate skill's Write merges it and the flow
  goes on with every milestone that doesn't depend on a review in REVIEW.md.
