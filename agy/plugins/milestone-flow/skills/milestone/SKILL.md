---
name: milestone
description: Work through a milestone-flow project's milestones and ad-hoc code requests via native `self` subagents (`invoke_subagent(TypeName="self", ...)`: branch, build, test, review, squash-merge) and go on to the next one; at a 🚦 gate stack the review into REVIEW.md, squash-merge, and keep going unless Wait-for: or a (you) blocker pauses. Use whenever the user asks to build, implement, fix, work on, start, or continue a milestone or code task — whether by natural phrasing ("build M1...", "work on M2", "let's go", "go gateless", "go", "go ahead", "continue", "next", "start M<n>", picking an INBOX item, or ad-hoc bug/demo fixes), compound turns (review reply + inbox + profile switch + go), or replying to a REVIEW.md.
---

# Milestone

First load the layout contract with the `layout` skill, unless it's already in this
conversation. It owns the workflow-doc allowlist, `After:` vs `Wait-for:` rules, and
checkpoint/squash-merge commit rules referenced below.

If the user asks to switch model routing profiles (`"switch to cost mode"`,
`"switch to cost-efficient mode"`, `"use cost profile"`, `"switch to smart mode"`,
`"use smart profile"`), run
`python3 <plugin_root>/scripts/model_profile.py set smart|cost` (where `<plugin_root>`
is two directories above this `SKILL.md`, i.e. [model_profile.py](../../scripts/model_profile.py)),
tell them the updated profile and that **both** profiles use `Gemini 4 Neon (XHigh)`
(`gemini-4-neon-xhigh`) as the orchestrator (`/model` if not already on Neon XHigh),
and continue if they also asked to run a milestone.

Apply this to the milestone the user named, or the first open milestone in Next.
For an ad-hoc code request outside a planned milestone (e.g. picking an INBOX item when
`Next` is empty, a quick bug fix, or a demo edit), still **never** edit code inline in
main chat: delegate the implementation to a native `self` subagent via
`invoke_subagent(TypeName="self", ...)` using the active profile's tier below.

If the user's message, or an uncommitted edit to REVIEW.md, replies to a review in
REVIEW.md, use the `gate` skill first: it accepts the review, puts it off or turns the
changes into a fix milestone. Then come back here if the user said to go on. Unaccepted
reviews in REVIEW.md don't stop you: once a gate is squash-merged to `main`, dependents
with `After: M<n>` proceed immediately; only milestones declaring `Wait-for: M<n>` (or
transitive dependents of one) wait for that review's acceptance.

## A fresh context for each milestone

Each milestone (and any ad-hoc code change) runs in its own native `self` subagent
(`invoke_subagent(TypeName="self", ...)`), giving the worker the exact default `agy`
harness, `<skills>`, MCP tools, and native `/agents` UX while orchestrator-only hooks
(`inbox_watch.py`, `model_profile.py hook`, `orchestrator_guard.py`) stay silent inside
subagents.

- **You are the worker:** do the steps below (and **Worker rules** at the bottom) for
  the one milestone your task names. Do not delegate it to another milestone worker.
- **You can't start subagents:** do the steps below yourself, one milestone after
  another, until **Stop**.
- **Otherwise** you orchestrate: a native `self` subagent builds every milestone and
  every ad-hoc code change, however small, and this main session edits **no** source,
  test, config, or product files inline (only the workflow and map files named in
  `layout`). Do **not** read `briefs/`, `docs/`, or source code, and do **not** probe
  the environment, run tests, or start building inline — delegate immediately after
  checking `git status` (Start step 2), reading `ROADMAP.md` and the target milestone
  file to pick the milestone and `Model`, and passing any user scope notes or
  constraints in the worker's prompt:

1. Start a native `self` subagent (`invoke_subagent`, `TypeName: "self"`, `Role: "M<n> Milestone Worker"`)
   with `"Run M<n> of <repo> from start to finish."`, your `Pick: <tier> — <why>` line,
   anything the user said about it, and explicit worker instructions:
   `"You ARE the milestone worker executing M<n> inline (do not delegate M<n> to another
   milestone worker). Read layout, milestone, and (for a gate) gate skills first, follow
   Start/Build/Check/Finish and Worker rules, and return ONLY the standard runner report
   via send_message."`
   **Domain skills & `heavy`:** native `self` subagents receive `<skills>` automatically
   plus `heavy_hint.py` and `fleet/note.py` at `SessionStart`, so you do not need to
   copy `heavy` or `fleet` boilerplate — still mention any domain skills the milestone
   needs (e.g. `ui-design` at `~/.gemini/config/plugins/ui-design/skills/ui-design/SKILL.md`
   and `mockup` at `~/.gemini/config/plugins/ui-design/skills/mockup/SKILL.md` for
   Web/Android UI, dashboard, frontend, or mockup milestones, requiring `ui_check.py`
   across desktop and mobile viewports; or `fleet`), and
   note if GPU or heavy-RAM jobs need `heavy -g` / `heavy -m`.
   **Model & Routing Profile (`smart` default vs `cost`):** the user's words win for the
   whole run (`"go on flash"`, `"go on pro"`, `"go on inherit"`, `"go on hydrogen"`,
   `"go on neon"`). Both `smart` and `cost` profiles keep the orchestrator and `/think`
   on **`Gemini 4 Neon (XHigh)` (`gemini-4-neon-xhigh`)**, unlocking all three execution
   tiers natively (`inherit` → Neon XHigh, `pro` → Hydrogen XHigh, `flash` → Hydrogen
   High). Follow the active routing profile reported at `SessionStart` or checked via
   `python3 <plugin_root>/scripts/model_profile.py get`:

   - **`smart` profile (default — max capability; Orchestrator & `/think` on `Gemini 4 Neon (XHigh)`):**
     - **Executor (all milestone execution & ad-hoc coding — engineering, UI/frontend/mobile, hard tasks, and docs):** always launch natively via
       `invoke_subagent(TypeName="self", Model="inherit", ...)` → `Gemini 4 Neon (XHigh)` (`gemini-4-neon-xhigh`).

   - **`cost` profile (cost-efficient — Orchestrator & `/think` on `Gemini 4 Neon (XHigh)`):**

   | The milestone / task is | How to launch | Resolves to |
   |---|---|---|
   | pure docs, plugin text, or trivial edits (`"go on flash"`) | `invoke_subagent` (`TypeName: "self"`, `Model: "flash"`) | Gemini 4 Hydrogen (High) (`gemini-4-hydrogen-tiered-high`) |
   | engineering work (default: new modules, features, plumbing, refactors, known-cause bugs, tests; `"go on hydrogen"` / `"go on pro"`) | `invoke_subagent` (`TypeName: "self"`, `Model: "pro"`) | Gemini 4 Hydrogen (XHigh) (`gemini-4-hydrogen-tiered-xhigh`) |
   | novel UI/frontend/mobile design, redesign, or visual mockup passes (`"go on neon"`) | `invoke_subagent` (`TypeName: "self"`, `Model: "inherit"`) | Gemini 4 Neon (XHigh) (`gemini-4-neon-xhigh`) — never leave novel UI design on `hydrogen-tiered-xhigh` |
   | a really hard task (novel architecture, unknown root-cause bug, complex rework after review, or failed-runner retry; `"go on neon"` / `"go on inherit"`) | `invoke_subagent` (`TypeName: "self"`, `Model: "inherit"`) | Gemini 4 Neon (XHigh) (`gemini-4-neon-xhigh`) natively from the Neon XHigh orchestrator |

   When two rows fit, take the harder. Say your pick and why in one line as you start it,
   and put it in the worker's prompt as `Pick: <tier> — <why>` (`inherit`, `pro`, or
   `flash`). Never pass raw model IDs to `invoke_subagent(Model=...)` (it strictly
   accepts `inherit | flash_lite | flash | pro`).
2. While it works, change nothing yourself, because it works in the same files: no git
   commands and no edits. Pass user messages with `send_message` and stop the worker
   with `manage_subagents` if the user says stop. An "inbox: …" note goes into INBOX.md
   as an uncommitted edit; if urgent (`!`), send it to the active `self` worker via
   `send_message`, otherwise the worker sorts it at Finish. A reply to a review
   (`M<n> ok`, `go`, comments on one) waits until the worker reports: then handle it
   with the `gate` skill, before the next worker starts.
3. Act on the worker's report:
   - **merged**: start a worker for the next milestone Start step 1 picks.
   - **ready**: the milestone is committed in a separate worktree. Tell the user where it
     is and how to merge it, and stop.
   - **gate**: the worker stacked a gate's review into REVIEW.md and squash-merged the
     milestone into `main`. Tell the user what to look at first in REVIEW.md, its
     questions and whether any `Wait-for:` milestone waits for it (usually none), in
     three to five lines, and go on: start a worker for the next milestone Start step 1
     picks.
   - **waiting on a job**: its `Job:` line names the PID and log. Run
     `python3 <plugin_root>/scripts/job_wait.py <PID> <log>` ([job_wait.py](../../scripts/job_wait.py))
     via `run_command` (`WaitMsBeforeAsync: 500`) and change nothing while it waits. When it
     ends, resume the worker via `send_message`: "Job <PID> ended; its last lines: … Go on
     with M<n>." If unreachable, start a new one: "Continue M<n> on its branch; job <PID>
     ended, its last lines: …".
   - **waiting on you**: a `(you)` step blocks the milestone, and its line is under
     Waiting on you. Start the next milestone that doesn't wait on it (neither `After:`
     nor `Wait-for:` on the blocked unmerged milestone); stop when none is left.
   - **needs the user**: ask the question. If the worker is still there, send it the
     answer with `send_message`. Otherwise record the answer as a dated bullet in
     `.agent/decisions.md`, remove the milestone's "waits for it" line, commit, and start
     a new worker: "Continue M4 on its branch; the user answered: …".
   - **anything else** (an error, no Status line, a stopped worker): read `git status`
     and the milestone file, tell the user where the milestone stands, and stop.

Stop as **Stop** below says, and report the workers' results in a few lines.

## 1. Start

1. Pick the milestone: the first in Next whose dependencies are satisfied — every
   milestone in its `After:` is already merged to `main` (in `.agent/archive/`), and
   every milestone in its `Wait-for:` is both merged and no longer waiting in REVIEW.md
   (nor transitively blocked by an unaccepted `Wait-for:` or an open `(you)` step). An
   unaccepted review in REVIEW.md alone never blocks an `After:` dependent once the gate
   is merged. When every milestone left waits, Stop.
   Read its file, ROADMAP.md and `.agent/decisions.md` whole.
2. Uncommitted changes: INBOX.md edits are the user's notes, so sort them now (Sort, in
   the `inbox` skill; fold current-branch edits into your working tree without a ceremony
   commit). REVIEW.md edits are the user's reply to a review: handle them with the `gate`
   skill before branching. Any other uncommitted change isn't yours: stop and ask.
3. Create the branch named in the file from main, or switch to it if it exists (the
   milestone was started before). Set `Status: active`, update Now in ROADMAP.md, and add
   your prompt's `Pick:` line to the Log (`- <date>: worker on <model> — <why>`) unless
   the Log has that line. Leave these uncommitted in the working tree so they ride with
   your first checkpoint commit (no standalone `start M<n>` commit).
4. **Gate:** before coding, unless the file has `## Checks`, start the
   `milestone-evaluator` subagent with "Plan checks for M<n>", its file and branch. Write
   its table into the file as `## Checks`, after Result. For a row whose Needs isn't
   `nothing`, reword its Result line (a ruling) or add the Plan step it names. Leave this
   in the working tree to ride with the first checkpoint commit (no standalone
   `plan checks` commit).

## 2. Build

- Tick each Plan step in the working tree when it's done (never make a standalone commit
  just to tick Plan boxes). Commit on the branch only at meaningful checkpoints —
  typically one commit for the working implementation + tests (carrying Start's
  `Status: active`, Now, and Checks updates), or a few logical checkpoint commits for a
  large multi-part feature. Before each commit, run quick tests of what it touches, not
  the full suites: they run once, in Check.
- When the goal and plan don't settle a question, decide it yourself and log it as a
  ruling (the layout's rule). Stop for a question only when every answer would be a
  guess. An `UNKNOWN` in the brief the Goal links to (`briefs/`) that this milestone's
  plan depends on is one: put it under Waiting on you, never invent the answer; the
  others don't stop you.
- **A long job** (a trial, a build, a training run): start it in the background with its
  output in a log file, and wait on it with `run_command` (`WaitMsBeforeAsync: 500`):
  `python3 <plugin_root>/scripts/job_wait.py <PID> <log>` (it ends with the job and
  prints the log's last lines). The PID is the job's own (have it write `$$` to a file),
  not `$!` of a wrapper that exits at once. Never poll in a foreground `sleep` loop. A
  worker that has to end while its job runs reports `Status: waiting on a job` with the
  PID and the log.
- An Inbox note starting with `!`: handle it after your current step (Sort rules). Other
  new notes wait for step 4.
- When the work shows the plan is wrong, change the plan and log why.
- A step marked `(you)`: list it under Waiting on you as the layout's `(you)` rule says,
  and go on; commit your branch checkpoint only if stopping here or handing back. When
  the user says it's done or ticks it in ROADMAP.md, tick it in the Plan and remove its
  line. If nothing else can go on without it, stop.

## 3. Check

1. Ensure all code changes are committed in a checkpoint commit on the branch, then run the
   full test suites and linters through `python3 <plugin_root>/scripts/suites.py <command>`
   ([suites.py](../../scripts/suites.py)): it records `HEAD` on pass. All must pass.
2. **Independent critique (`deep_review_workflow.py` on `🚦` gates; `milestone-reviewer` on non-gates):**
   - **🚦 Gate:** however small the diff, run 3-slice read-only `run_workflow` review on
     `<base>...<commit>`: `run_workflow(ScriptPath="<plugin_root>/scripts/deep_review_workflow.py", Args={"diff_range": "<base>...<commit>", "milestone_file": "<path>", "model": "inherit"}, Description="3-slice gate review of M<n>")`
     ([deep_review_workflow.py](../../scripts/deep_review_workflow.py); bounded diffs, 3
     slices on `inherit`, deterministic dedupe). `<base>` is the last commit on `main` that
     added a gate's file (`# M<n> 🚦` heading) to `.agent/archive/`, or `.agent/README.md` if
     none (`git log -1 --diff-filter=A --format=%H main -- <files>`). `<commit>` is step 1's
     commit. **Fallback:** if `run_workflow` fails or is unavailable, run `milestone-reviewer`
     (`invoke_subagent`, `TypeName: "milestone-reviewer"`, `Model: "inherit"`, or `"research"`)
     on `<base>...<commit>` and log why in `## Log`.
   - **Not a gate:** start `milestone-reviewer` (`invoke_subagent`,
     `TypeName: "milestone-reviewer"`, `Model: "inherit"`) on `main...<commit>` with the
     milestone file path and `## Result` lines for fresh-context critique plus targeted
     read-only verification on throwaway data before squash-merge. Never run
     `deep_review_workflow.py` or `run_workflow` on non-gate milestones. **Narrow skip rule:**
     skip only when, excluding milestone-flow bookkeeping (`ROADMAP.md`, `INBOX.md`,
     `.agent/`), the branch modifies at most one non-executable prose/doc file (`README.md`,
     `docs/*.md`, `notes/*.md`, `book/posts/*.md` — never skip if code, tests, scripts,
     configs, hooks, agent prompts, or `SKILL.md` changed, or `>=2` files changed); log the
     skip reason in `## Log`. (`milestone-evaluator` and `REVIEW.md` remain `🚦`-gate only.)
   - **On-demand audit:** on explicit audit asks (`"deep review"`, `"audit <range>"`), call
     `deep_review_workflow.py` (`Args={"diff_range": "<base>..<head>", "model": "inherit"}`)
     or `scripts/deep_review.py prepare|dedupe` (`gate` skill).
   - If neither workflow nor subagent can run, log it (and note in `REVIEW.md` on a gate).
3. While it runs, use the result as the user would (commands, pages via Playwright MCP over
   `http://127.0.0.1:<port>/`, never `file://`; screenshots in `.agent/review/M<n>/` for
   gates or `.playwright-mcp/` otherwise — never `brain/<id>/scratch/`). Always use
   throwaway temp dirs/env overrides, never real user data, config, or installed tools.
4. Check every line of the milestone's Result. If one can't hold, say why in the Log,
   and in REVIEW.md if it's a gate. If one needs a `(you)` step that's still open, stop
   after step 7.
5. Whenever `milestone-reviewer` ran (both `🚦` gates and non-gate milestones), or
   `deep_review_workflow.py` on a `🚦` gate, wait for its report and never finish,
   squash-merge, or report without it. Fix real findings; log dismissed ones in `## Log`.
6. **Gate:** after the code review's findings are handled, start the
   `milestone-evaluator` subagent (fresh context) with the milestone id, its branch and
   `<base>`. It runs the planned checks, and its table marks each Result line. A `fail`
   or `not checked` that you can fix or run yourself sends you back to work, once; then
   run the evaluator again. What the second run still marks `fail` or `not checked` goes
   into REVIEW.md as an open item for the user, under "What could still be wrong", with
   the evaluator's evidence. Put its table in the review's "Try it" or "What the tests
   guarantee" only for lines that pass. If you can't start a subagent, say in the review
   that no evaluator ran.
7. Fixes since step 1 get quick tests and a review-fix checkpoint commit. If a review ran
   and they changed code, review their diff (`<step 1 commit>..HEAD`) once with single-pass
   `milestone-reviewer`, wait for it, and fix what it finds without another review. Then run
   the full suites once more through `suites.py`, so the branch's code commit before Finish
   has passed them.

## 4. Finish

1. Sort the Inbox (Sort rules) in the working tree, so notes written during the work count.
2. **Project maps:** if the root `AGENTS.md` (or `GEMINI.md` / legacy `CLAUDE.md`) has a
   `## Map` section, bring the root map and the folder instruction files of the folders
   the branch changed (`git diff --stat main...HEAD`) in line with the code, on the
   branch; leave a file alone whose folder's facts didn't change (fold into the Finish
   commit; no standalone `docs(map)` commit).
3. **Project notes:** if `notes/index.md` exists, update the notes with the `notes` skill
   (Update), on the branch (fold into the Finish commit).
4. **Project book:** if `book/` (`book/posts/` or `book/glossary.md`) exists, run the
   `book` skill (Update) on the branch before squash-merge: write a human-facing post
   (and update `book/glossary.md` if needed) for user-facing feature milestones and
   architectural/system-understanding milestones, skip tiny internal refactors, run
   `check_book.py`, and fold the edits into the Finish commit.
5. **Cross-repo skill lessons (outside `agy/toolkit`):** stage durable recurring pitfalls or
   tool/environment facts via
   `python3 ~/.gemini/config/plugins/milestone-flow/scripts/skill_queue.py append --skill <name> --kind <pitfall|verification|workflow|fact> --label measured --fact "<lesson>" --check "<verifiable check>" --evidence "<where>"`.
   Never edit `agy/toolkit` branches from another repo.
6. **Gate:** write REVIEW.md (`gate` skill), set `Status: done`, `git mv` the milestone to
   `.agent/archive/`, update ROADMAP.md (`Done recently`, `Now`, `Waiting on you`), commit
   Finish/review once on the branch, and squash-merge (`git checkout main && git merge
   --squash <branch> && git commit -m "<type>(<scope>): <summary>" && git branch -D
   <branch>`). Continue with Next; a worker reports `gate`. (Separate worktree: stop at
   review commit on the branch.)
7. **Not a gate:** set `Status: done`, `git mv` to `.agent/archive/`, update ROADMAP.md
   (`Done recently` keeps 3, `Now`), commit Finish once on the branch, squash-merge into
   `main` (`git checkout main && git merge --squash <branch> && git commit -m
   "<type>(<scope>): <summary>" && git branch -D <branch>`), and continue (separate
   worktree: commit with `Ready-to-land: M<n>`, report `ready`).

## Stop

Stop, and report in a few lines, when:

- every milestone left in Next waits (on `Wait-for:`, an unmerged `After:`/`Wait-for:`
  chain, or an open `(you)` blocker in Start step 1): name what holds them back, the
  review or `(you)` step that frees the most first;
- Next is empty: say so, and name the Inbox ideas you'd schedule next;
- you need the user: a question only they can answer, a `(you)` step the work can't go
  on without, or an action that is destructive, irreversible or reaches outside the
  project. Leave the milestone active, put it under Waiting on you ending in "waits for
  it", and put the question at the top of your reply.

End every report with the lines under Waiting on you, if there are any.

## Worker rules (when running as the delegated `self` subagent)

When invoked by the orchestrator to run one milestone (or an ad-hoc code change):

1. Execute only the one milestone your task names (steps 1–4 above). Do not start the next
   milestone; the orchestrator does that. Run `milestone-reviewer` (Check step 2) on every
   non-gate milestone before squash-merge unless Check step 2's narrow single-file prose/doc
   skip rule applies (never `deep_review_workflow.py` on non-gates); at a 🚦 gate, both
   Check step 2's `deep_review_workflow.py` (or `milestone-reviewer` fallback) and
   `milestone-evaluator` (Check step 6) must run, however small the diff.
2. You cannot ask the user directly. Where this skill says to stop for the user, commit
   what you have, leave the milestone active, and return the report below via `send_message`.
3. If `brief_gate.py` refuses your first source file because the project has no brief yet,
   do not write the brief and do not bypass it: put `"run the think skill for <problem>"`
   under Waiting on you in ROADMAP.md and return `Status: waiting on you`.
4. **Resource caps, context hygiene, and UI gate:**
   - **RAM & GPU (`heavy`):** wrap GPU jobs in `heavy -g [-m <SIZE>] <cmd>` and heavy-RAM
     jobs in `heavy -m <SIZE> <cmd>` (e.g. `heavy -m 8G`) when `heavy` is installed.
   - **Long jobs:** wait with `job_wait.py` via `run_command` (`WaitMsBeforeAsync: 500`);
     never poll in a foreground `sleep` loop or `until ! pgrep -f "<name>"`.
   - **Context hygiene (~400K ceiling):** search with `rg -n`, read bounded line ranges,
     redirect verbose logs to files and inspect tails/failures, and delegate broad
     exploration to a focused subagent.
   - **UI quality gate (`ui_check.py`):** on any UI, frontend, dashboard, or mobile
     screen work, load `ui-design` (`skills/ui-design/SKILL.md`) and `mockup`
     (`skills/mockup/SKILL.md`) if installed under `~/.gemini/config/plugins/ui-design/`,
     run `python3 ~/.gemini/config/plugins/ui-design/scripts/ui_check.py <url-or-path> --out /tmp/ui-check`
     across desktop (`1440×900`) and Android mobile (`412×915`) viewports (0 defects),
     and visually inspect the screenshots with `read_file` before finishing.
   - Run the full test suites through `scripts/suites.py <command>` before calling a
     milestone done.
5. Return ONLY this standard runner report to the orchestrator via `send_message`:

   ```
   Status: merged | ready | gate | waiting on a job | waiting on you | needs the user
   <Two to five lines: what the user can see or do now, in their terms.>
   Inbox: <the notes you acted on, or "none">
   Waiting on you: <the lines under Waiting on you in ROADMAP.md, or "none">
   Job: <only with "waiting on a job": "<PID> <log path>" of the job that still runs>
   Question: <only with "needs the user": the question and its options, and which decisions or archived rulings you checked>
   ```
