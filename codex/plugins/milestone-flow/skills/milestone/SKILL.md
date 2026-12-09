---
name: milestone
description: Work through a milestone-flow project's milestones and ad-hoc code requests via delegated subagents (`milestone-runner`, `milestone-reviewer`, `milestone-evaluator`): branch, build, verify via suites.py, independent review, and squash-merge; at a 🚦 gate stack the review into REVIEW.md, squash-merge, and keep going unless Wait-for: or a (you) blocker pauses. Use whenever the user asks to build, implement, fix, work on, start, or continue a milestone or code task ("go", "let's go", "go ahead", "go gateless", "continue", "next", "start M<n>", picking an INBOX item, ad-hoc bug/demo fixes, or replying to REVIEW.md).
---

# Milestone

First load the [layout reference](../../references/layout.md) (via the `layout` skill),
unless it is already in this conversation. It owns the workflow-doc allowlist,
`After:` vs `Wait-for:` rules, milestone sizing, and checkpoint + squash-merge commit
rules referenced below.

Apply this to the milestone the user named, or the first unblocked milestone in `Next`.
For an ad-hoc code request outside a planned milestone (picking an `INBOX.md` item when
`Next` is empty, a quick bug fix, or a demo edit), still **never** edit code inline in
the main session: delegate the implementation to `milestone-runner` using the dynamic
model table below.

If the user's message, or an uncommitted edit to `REVIEW.md`, replies to a waiting
review, handle it with the [gate skill](../gate/SKILL.md) first (accept, `later`, or turn
changes into a fix milestone), then return here if the user asked to go on. Unaccepted
reviews in `REVIEW.md` never block `After: M<n>` dependents once `M<n>` is merged to
`main`; only `Wait-for: M<n>` dependents (or transitive dependents of one) wait.

## Orchestrator vs runner boundary

Every milestone (and any ad-hoc code edit) runs its implementation in a fresh
`milestone-runner` subagent so the main orchestrator context stays lean:

- **If you are `milestone-runner`:** work ONLY on the one assigned milestone in its
  designated checkout/branch. Follow **Build** and **Check step 1 & 3–4** (commit
  checkpoints, run `suites.py <full suite command>`, verify observable results on
  throwaway data), then hand back with the standard runner report. Do not start the next
  milestone and do not land `main` yourself unless explicitly instructed.
- **If you are the main orchestrator:** edit **no** source, test, config, or product
  files inline (`orchestrator_guard.py` enforces this on `apply_patch`). Do **not** read
  source trees, probe the environment, run builds/tests, or start implementing inline —
  check `git status` (Start step 2), read `ROADMAP.md`, `INBOX.md`, `.agent/decisions.md`,
  and the target milestone file, handle `🚦` gate planning (`milestone-evaluator`), pick
  model & reasoning effort from the table below, and spawn `milestone-runner` immediately.
  The main orchestrator owns `milestone-evaluator` dispatch, `milestone-reviewer` dispatch,
  workflow/map Finish edits (`ROADMAP.md`, `REVIEW.md`, `.agent/archive/`, `AGENTS.md`,
  opt-in `notes/`), and local squash-merge landing.
- **If subagent delegation is unavailable:** say so explicitly and execute Start → Build →
  Check → Finish directly in the current session.

## Dynamic model and reasoning effort table

| Role & task scope | Agent | Model | Reasoning effort |
|---|---|---|---|
| Docs, skill text, plumbing, or an established pattern | `milestone-runner` | `gpt-6.2-sol` | `medium` |
| A small implementation or a bug with a known cause | `milestone-runner` | `gpt-6.2-sol` | `high` |
| A new design, work across many modules, unknown root-cause bug, review rework, or failed-runner restart | `milestone-runner` | `gpt-6.2-astra` | `high` |
| Routine non-gate diff review (`main...<commit>`) or review-fix diff (`<step 1 commit>..HEAD`) | `milestone-reviewer` | `gpt-6.2-sol` | `high` |
| `🚦` gate 3-lens parallel diff review (`<base>...<commit>`, 3 parallel subagents) or on-demand deep audit | `milestone-reviewer` | `gpt-6.2-astra` | `high` |
| Single-pass `🚦` gate fallback or complex/multi-module non-gate diff review | `milestone-reviewer` | `gpt-6.2-astra` | `high` |
| `🚦` gate check planning (Start) and independent check execution (Check) | `milestone-evaluator` | `gpt-6.2-sol` | `medium` |

When multiple rows fit, choose the higher tier. User model/effort overrides win for the
entire run, keeping the table pick for any setting left open. Announce the pick and
reason in one line when spawning, pass it to the spawn tool, and log
`- <date>: runner on <model> (<effort>) — <why>` in the milestone's `## Log`.

While a runner works in the same checkout, change nothing yourself (no git commands, no
file edits). An `"inbox: …"` note goes into `INBOX.md` uncommitted; a review reply waits
until the runner finishes.

Act on the runner's report:
- **ready** (work verified on branch with `suites.py` passing): run Check step 2
  (`milestone-reviewer`), Check step 6 (`milestone-evaluator` at `🚦` gates), dispatch
  rework if needed, then run Finish and squash-merge into `main` (for a separate worktree,
  tell the user where it is and how to merge, then stop).
- **waiting on a job**: its `Job:` line names `<PID> <log>`. Wait in a persistent shell
  using `python3 <plugin_root>/scripts/job_wait.py <PID> <log>` ([job_wait.py](../../scripts/job_wait.py))
  and resume/restart the runner with the tail lines when the job ends.
- **waiting on you**: a `(you)` step blocks this milestone and is listed under `Waiting on you`.
  Start the next milestone that does not depend on it (neither `After:` nor `Wait-for:`);
  stop when none is left.
- **needs the user**: ask the user the question; once answered, record durable decisions
  in `.agent/decisions.md` and resume/restart the runner on its branch.

## 1. Start

1. Pick the first milestone in `Next` whose dependencies are satisfied: every milestone in
   its `After:` is already merged to `main` (in `.agent/archive/`), and every milestone
   in its `Wait-for:` is both merged and no longer waiting in `REVIEW.md` (nor
   transitively blocked by an unaccepted `Wait-for:` or an open `(you)` step). When every
   milestone left waits, go to **Stop**.
   Read the milestone file, `ROADMAP.md`, `INBOX.md`, and `.agent/decisions.md` whole.
2. Uncommitted changes: `INBOX.md` edits are user notes (sort via the [inbox skill](../inbox/SKILL.md)
   without a ceremony commit); `REVIEW.md` edits are the user's review reply (handle via
   the [gate skill](../gate/SKILL.md) before branching). Any other uncommitted change isn't
   yours: stop and ask.
3. Create the branch named in the milestone file from `main`, or switch to it if it
   already exists. Set `Status: active`, update `## Now` in `ROADMAP.md`, and log the
   model `Pick:` line in `## Log`. Leave these uncommitted in the working tree so they
   ride with the first checkpoint commit (no standalone `start M<n>` commit).
4. **Gate (`🚦`) only:** before coding, unless the file already has `## Checks`, spawn
   `milestone-evaluator` (`gpt-6.2-sol`, `medium`) with `"Plan checks for M<n>"`, its
   file path, and branch. Write its table under `## Checks` after `## Result`. For any
   row whose `Needs` isn't `nothing`, reword the Result line (logging a `(ruling)`) or add
   the Plan step it names. Leave uncommitted for the first checkpoint commit.

## 2. Build (in `milestone-runner`)

- In a project with no source yet, `brief_gate.py` blocks the first source file via
  `apply_patch` until `briefs/*.md` (or `.no-brief` for throwaway repos) exists. If
  blocked, do not invent or bypass the brief: add `"run the think skill for <problem>"`
  under `Waiting on you` and report `Status: waiting on you`.
- Tick each Plan step in the working tree as it finishes (never commit just to tick boxes).
  Commit on the branch only at meaningful checkpoints — typically one commit for the
  working implementation + tests (carrying Start's `Status: active`, `Now`, and `Checks`),
  or a few logical checkpoints for large multi-part work. Run quick targeted tests before
  each commit; full suites run once in Check.
- Decide unsettled details yourself and log each consequential call as a `(ruling)` in
  `## Log` (what — why — cost if wrong). Stop only for an `UNKNOWN` in a linked brief
  that blocks this Plan or when every answer would be a pure guess.
- **Long jobs & GPU/RAM locks:** wrap GPU jobs in `heavy -g [-m SIZE] <cmd>` and
  high-RAM jobs in `heavy -m SIZE <cmd>` when `heavy` is installed (inspect active leases
  with [machine_lock.py](../../scripts/machine_lock.py)). Wait on long background jobs
  with `python3 <plugin_root>/scripts/job_wait.py <PID> <log>` ([job_wait.py](../../scripts/job_wait.py)) —
  never poll with raw shell `sleep`/`pgrep` loops (`command_guard.py` blocks them).
- Handle `!` urgent Inbox notes after the current step; other notes wait for Finish.
- A `(you)` step goes under `Waiting on you` in `ROADMAP.md`; continue independent Plan
  steps and stop only when nothing else can proceed.

## 3. Check

1. Ensure all code changes are committed in a checkpoint commit on the branch, then run
   the project's full test suites and linters through
   `python3 <plugin_root>/scripts/suites.py <command>` ([suites.py](../../scripts/suites.py)):
   it records `HEAD` on pass (required by `command_guard.py` before `git merge --squash`).
   All checks must pass.
2. **Independent critique (3-lens parallel `deep_review.py` on `🚦` gates; single-pass `milestone-reviewer` on non-gates):**
   - **Not a gate:** spawn single-pass `milestone-reviewer` (`gpt-6.2-sol` `high`, or
     `gpt-6.2-astra` `high` for complex/multi-module diffs) on `main...<commit>` with the
     milestone file path and `## Result` lines for fresh-context read-only critique and
     targeted throwaway verification before squash-merge (never run 3-lens `deep_review.py`
     on non-gate milestones). **Narrow skip rule:** skip ONLY when, excluding milestone-flow
     bookkeeping (`ROADMAP.md`, `INBOX.md`, `.agent/`), the branch modifies at most one
     non-executable prose/doc file (`README.md`, `docs/*.md`, `notes/*.md` — never skip if
     code, tests, scripts, configs, hooks, agent TOMLs, or `SKILL.md` changed, or `>=2`
     files changed); log the skip reason in `## Log`.
   - **`🚦` Gate (3-lens parallel deep review):** however small the diff, review
     `<base>...<commit>` (where `<base>` is the last commit on `main` adding a gate file
     `# M<n> 🚦` to `.agent/archive/`, or `.agent/README.md` if none:
     `git log -1 --diff-filter=A --format=%H main -- <files>`) via
     [deep_review.py](../../scripts/deep_review.py) + 3 parallel read-only
     `milestone-reviewer` subagents (`gpt-6.2-astra`, `high`):
     1. Slice the diff into noise-filtered bounded `-U6` chunks (`<=350` lines, `<=4`
        files/chunk, `<=4` chunks / `<=1400` total lines) and generate per-lens prompts in a
        throwaway temp dir:
        `python3 <plugin_root>/scripts/deep_review.py prepare --repo . --range <base>...<commit> --milestone-file <path> --out "$TMP/deep-review"`
     2. If `manifest.json` reports `"status": "empty"`, log that no reviewable code remained
        after noise filtering. Otherwise, for each chunk (up to 2 chunks concurrently), spawn
        **3 parallel read-only `milestone-reviewer` subagents** (`gpt-6.2-astra`, `high`) —
        one per lens (`logic_state_edge_cases`, `live_env_io_integration`,
        `invariants_security_verification`) — using the generated prompt files in
        `"$TMP/deep-review/prompts/"` so each returns strict JSON (`{"slice": ..., "chunk_id": ..., "findings": [...]}`).
     3. Combine the slice outputs into `"$TMP/deep-review/raw-slices.json"` (or pass each
        slice file via repeatable `--input`) and run deterministic deduplication + rendering:
        `python3 <plugin_root>/scripts/deep_review.py dedupe --input "$TMP/deep-review/raw-slices.json" --manifest "$TMP/deep-review/manifest.json" --out "$TMP/deep-review"`
     4. **Fallback:** if parallel subagent fan-out is unavailable or all slices fail/time
        out, fall back to a single-pass `milestone-reviewer` (`gpt-6.2-astra`, `high`) on
        `<base>...<commit>` and log why in `## Log` (and note it in `REVIEW.md`).
   - **On-demand deep audit:** on explicit audit requests (`"deep review"`, `"audit <range>"`),
     run the same `deep_review.py prepare` → 3 parallel read-only `milestone-reviewer`
     subagents (`gpt-6.2-astra`, `high`) → `deep_review.py dedupe` flow (see
     [gate skill](../gate/SKILL.md)).
   - If subagent review cannot run at all, log why in `## Log` (and note it in `REVIEW.md`
     on a gate).
3. Exercise the result as the user would on throwaway temp dirs/env overrides (never real
   user data, config, or installed tools).
4. Verify every `## Result` line; log any shortfall in `## Log` (and `REVIEW.md` at a gate).
5. Always wait for `milestone-reviewer`'s report before finishing or merging. Fix real
   findings (delegating code fixes to `milestone-runner`); log dismissed findings in
   `## Log`.
6. **`🚦` Gate only:** after review findings are handled, spawn `milestone-evaluator`
   (`gpt-6.2-sol`, `medium`) with the milestone id, branch, and `<base>`. Any `fail` or
   `not checked` you can fix sends you back to work once, followed by a second evaluator
   run. Anything still `fail` or `not checked` after the second run goes into `REVIEW.md`
   under "What could still be wrong" with the evaluator's evidence.
7. Review/evaluator code fixes get quick tests, a review-fix checkpoint commit, one
   follow-up `milestone-reviewer` pass on `<step 1 commit>..HEAD` (`gpt-6.2-sol`, `high`)
   if code changed, and one final full `suites.py` run so the branch's pre-Finish commit
   is recorded as passed.

## 4. Finish

1. Sort `INBOX.md` in the working tree (`inbox` skill) so notes added during the work count.
2. **Project maps:** if root `AGENTS.md` (or legacy `CLAUDE.md`) has `## Map`, update the
   root map and folder `AGENTS.md` files for folders touched by
   `git diff --stat main...HEAD` (fold into the Finish commit; no standalone `docs(map)`
   commit).
3. **Project notes:** if `notes/index.md` exists, update affected notes via the
   [notes skill](../notes/SKILL.md) (fold into the Finish commit).
4. **Cross-repo skill lessons (outside `codex/toolkit`):** stage durable recurring
   pitfalls or device/SDK/tool facts via [skill_queue.py](../../scripts/skill_queue.py):
   `python3 <plugin_root>/scripts/skill_queue.py append --skill <name> --kind <pitfall|verification|workflow|fact> --label measured --fact "<lesson>" --check "<verifiable check>" --evidence "<where>"`.
   Never edit `codex/toolkit` branches from another repository.
5. **`🚦` Gate:** write/stack `REVIEW.md` ([gate skill](../gate/SKILL.md)), set
   `Status: done`, `git mv` the milestone to `.agent/archive/`, update `ROADMAP.md`
   (`Done recently` keeps 3, `Now`, `Waiting on you`), commit Finish/review once on the
   branch, and squash-merge into `main`:
   `git checkout main && git merge --squash <branch> && git commit -m "<type>(<scope>): <summary>" && git branch -D <branch>`.
   Report the review summary in 3–5 lines and immediately continue with the next
   unblocked milestone in `Next`. (Separate worktree: set `Status: review`, commit on
   branch, report `REVIEW.md` path, and stop.)
6. **Not a gate:** set `Status: done`, `git mv` to `.agent/archive/`, update `ROADMAP.md`
   (`Done recently` keeps 3, `Now`), commit Finish once on the branch, squash-merge into
   `main` (`git checkout main && git merge --squash <branch> && git commit -m "<type>(<scope>): <summary>" && git branch -D <branch>`),
   and continue with the next unblocked milestone. (Separate worktree: commit with
   `Ready-to-land: M<n>` and stop.)

## Stop

Stop and report in a few lines when:
- every milestone left in `Next` waits (on `Wait-for:`, an unmerged dependency chain, or
  an open `(you)` blocker): name what holds them back, most-unblocking review or `(you)`
  step first;
- `Next` is empty: say so and name Inbox ideas worth scheduling next;
- you need the user (an unanswerable question, a blocking `(you)` step, or a destructive/
  irreversible/outward action): leave the milestone `active`, list it under `Waiting on you`
  ending in `"waits for it"`, and put the question at the top of your reply.

End every report with the lines under `Waiting on you`, if any.
