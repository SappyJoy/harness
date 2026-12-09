---
name: gate
description: Review gates in a milestone-flow project. Stacks a review into REVIEW.md when a 🚦 milestone finishes, squash-merges it to main, and continues non-blocked milestones; handles user replies (accept, `later`, or changes as a fix milestone). Use when a gate milestone is done, or when the user replies to a review in REVIEW.md ("M<n> ok", "reviewed, go", "later", or change requests).
---

# Gate

First load the [layout reference](../../references/layout.md) (via the `layout` skill),
unless it is already in this conversation.

Pick the mode:

- **Write**: the current milestone is a `🚦` gate and its checks/review/evaluation are done.
- **Accept**: the user accepts (`go`, `ok`, `M<n> ok`, looks good), with or without comments.
- **Later**: the user will look later (`later`, not now, busy).
- **Changes**: the user wants changes in a reviewed milestone (**Rework**, if still
  unmerged in a separate worktree).

A reply covers every review in `REVIEW.md`: plain `go` accepts them all, `M<n> ok`
accepts one at any time, and `go, M<n> later` keeps one for later.

## `REVIEW.md`

Exists only while one or more reviews wait for the user. It is a composed, stacked file:
one `# Review: M<n> 🚦 <Title>` section per waiting gate separated by `---`, newest
first; with two or more waiting reviews, it opens with a `# Reviews waiting` summary
table at the top. Screenshots, demos, and review evidence live in `.agent/review/M<n>/`.

- **Waiting:** the agent stacked its review in `REVIEW.md`, squash-merged the milestone
  into `main`, and kept going with `Next` (including `After:` dependents; only
  `Wait-for:` dependents wait).
- **Put off:** the user replied `later`; a `Put off` line under its title keeps it quiet.
  Any `Wait-for:` dependents still wait.
- **Unmerged:** a separate worktree gate (`Status: review`): the session stopped with the
  review in its worktree, and acceptance hands it off to land.

A review should take five minutes and answer three questions without the transcript:
what changed, what proves it, and what could still be wrong. Uncommitted edits to
`REVIEW.md` are the user's reply, as binding as a chat message.

## Write

One or two screens, in this shape:

```markdown
# Review: M<n> 🚦 <Title>

## Scoreboard

<Only for work a target decided (Scoreboard below).>

## Try it

<For a CLI or TUI result, first its recorded demo:
`asciinema play .agent/review/M<n>/<name>.cast`, and what the recording shows.
Then the commands to run or pages to open, each followed by trimmed real output;
screenshots linked from .agent/review/M<n>/.>

## What changed for you

<Optional: two to five bullets, in the user's terms, for what Try it doesn't show.
In a project with notes: link the milestone's journal note under `notes/journal/`
(angle-bracketed if the filename has spaces, e.g. `notes/journal/M9 Title.md`).>

## What the tests guarantee

<One plain sentence per test or group of tests: what holds for the user, not how it is
checked. Then the test command and how many tests pass.>

## What could still be wrong

<Short bullets: what wasn't tried, which Result lines rest on judgment instead of a test,
what tests can't see, and any open evaluator/reviewer gaps.>

## Size of the change

<Table: part of the project (module or directory) | lines added and removed.>

## Rulings you might overturn

<The two to five rulings since the last gate that matter most, one line each. End with:
All rulings are in the milestones' Logs.>

## Inbox notes I acted on

<One line per note. Omit if none.>

## Questions

<Numbered; only decisions that need the user; five at most. Omit if none.>

## When you reply

M<n> is squash-merged to `main`; I went on with <Next, or "nothing left in Next">. <If any milestone declares Wait-for: M<n>: <M<k>, …> wait for your answer. | Nothing is blocked on this review.> Reply `M<n> ok` with any comments; changes you ask for become a fix milestone. `later` keeps this review here, quietly.
<If other reviews are in the file: `go` accepts them all; `go, M<n> later` keeps one.>
```

- Run every listed command and paste trimmed real output. For a UI or HTML page, capture
  the actual result under `.agent/review/M<n>/`, inspect it, and link it.
- Demo for a CLI or TUI: write `.agent/review/M<n>/<name>.demo.sh` (throwaway data only,
  20–60 seconds) and record with the bundled [demo recorder](demo.sh):

  ```sh
  sh <this skill dir>/demo.sh rec .agent/review/M<n>/<name>.cast .agent/review/M<n>/<name>.demo.sh [COLSxROWS]
  sh <this skill dir>/demo.sh gif .agent/review/M<n>/<name>.cast notes/assets/<name>.gif
  ```

  Make the GIF (under 2 MB) only in a project with `notes/index.md` and embed it in the
  milestone's journal note as `![[<name>.gif]]`.
- **Tests guarantee:** derived from tests added/changed since `<base>`
  (`git diff <base>...HEAD -- <test files>`). Every Result line not covered by a test
  goes under "What could still be wrong".
- **Could still be wrong:** honest, never "Nothing". If Check step 2's 3-lens parallel
  [deep_review.py](../../scripts/deep_review.py) gate review (`logic_state_edge_cases`,
  `live_env_io_integration`, `invariants_security_verification` across 3 parallel read-only
  `milestone-reviewer` subagents on `gpt-6.2-astra` `high`, bounded noise-filtered `-U6`
  diffs `<=350L`/`<=4` files/chunk) fell back to single-pass `milestone-reviewer`, had
  partial/failed/timed-out slices, or omitted files under its diff budget cap
  (`omitted_files`), state that here explicitly; also list any open `milestone-evaluator`
  gaps.
  - **On-demand deep audit (outside a gate):** prepare bounded slices with
    `python3 <plugin_root>/scripts/deep_review.py prepare --repo <path> --range <base>..<head> --out "$TMP/deep-review"`,
    dispatch 3 parallel read-only `milestone-reviewer` subagents (`gpt-6.2-astra`, `high`)
    using the generated `prompts/` files (`logic_state_edge_cases`, `live_env_io_integration`,
    `invariants_security_verification`), and combine outputs via
    `python3 <plugin_root>/scripts/deep_review.py dedupe --input "$TMP/deep-review/raw-slices.json" --manifest "$TMP/deep-review/manifest.json" --out "$TMP/deep-review"`.
- **Size:** group `git diff --numstat main...HEAD` by module or top-level directory.
- **Rulings:** collect `(ruling)` Log lines added since `<base>`
  (`git diff <base>...HEAD -- .agent/milestones ':(glob).agent/archive/M*.md' | grep '^+.*(ruling)'`).
- **Scoreboard** (for target-decided experiments): include the Target from
  `.agent/decisions.md`, a table `Round | Option | <metrics> | Limits`, the chosen option,
  the reversible runner-up, and why this round is a gate.
- Handle any uncommitted edits to `REVIEW.md` first before stacking a new review.
- If `REVIEW.md` already holds reviews, prepend the new review separated by `---`, and
  with two or more reviews open with:

  ```markdown
  # Reviews waiting

  | Review | Holds back |
  |---|---|
  | M5 🚦 <Title> | M8 (`Wait-for: M5`) |
  | M7 🚦 <Title> | nothing |

  <Start with M5: it frees the most. | All merged; nothing is blocked.> `go` accepts them all, `M5 ok` accepts one.
  ```

  List only `Wait-for:` (direct or transitive) or unmerged worktree blocks under `Holds back`,
  ordered most-blocking first then newest first.

Then immediately, without waiting for the user:

1. Under `Waiting on you` in `ROADMAP.md`, add
   `- [ ] Review M<n> — in REVIEW.md; <M<k>, … wait for it (Wait-for) | nothing waits for it>`,
   and note in the milestone Log that its review is stacked in `REVIEW.md` and work continued.
2. Not in a separate worktree: set `Status: done`, `git mv` the milestone to
   `.agent/archive/`, move it to `Done recently` (keep 3), update `Now`, commit Finish +
   review once on the branch, and squash-merge into `main`
   (`git checkout main && git merge --squash <branch> && git commit -m "<type>(<scope>): <summary>" && git branch -D <branch>`).
3. Reply in 3–5 lines with what to look at first, any questions, and whether any `Wait-for:`
   milestone waits, then immediately continue with the [milestone skill](../milestone/SKILL.md)
   on the next unblocked milestone (including `After: M<n>` dependents).

**In a separate worktree:** stop at the review instead — set `Status: review`, list
`- [ ] Review M<n> — in <worktree>/REVIEW.md; waits for it` under `Waiting on you`,
commit `docs(review): …` on the milestone branch, and reply with step 3's lines plus the
`REVIEW.md` path.

## Accept

Check for stray uncommitted changes outside `INBOX.md` and `REVIEW.md` first; stop and
ask if any exist. For each accepted review:

1. Sort comments from chat, `git diff HEAD -- REVIEW.md`, and new `INBOX.md` notes via
   the [inbox skill](../inbox/SKILL.md). Record answers to questions in `.agent/decisions.md`
   (edited in place). Requested changes go to **Changes** below.
2. Append the review to the end of its milestone file under `## Review` starting with
   `Accepted <date>.` and a one-line comment summary. Move `.agent/review/M<n>/` to
   `.agent/archive/M<n>-review/` and fix links. Remove its `Waiting on you` line and `---`
   divider; update or drop `# Reviews waiting`, and delete `REVIEW.md` if empty.
3. For an unmerged worktree gate: set `Status: done`, `git mv` to `.agent/archive/`,
   update `Done recently` (keep 3), update `Now`, commit `docs(review): accept M<n>`, and
   squash-merge into `main` (deleting the branch with `git branch -D`). For an already
   merged gate, update `Now` and commit `docs(review): accept M<n>`.
4. Any `Wait-for: M<n>` milestones are now unblocked; continue with `milestone` if the
   user said to go on.

## Later

1. Check stray uncommitted changes and sort any comments as in Accept step 1.
2. Add `Put off <date>: try it when you can, then reply "M<n> ok", with any comments.`
   under the review's heading in `REVIEW.md` and note it in the milestone Log. (For an
   unmerged worktree gate, also land it per Accept steps 3–4 and update its Waiting line.)
3. Commit `docs(review): put off M<n>` and continue with the `milestone` skill.

## Changes

When the user wants changes in an already merged milestone `M<n>`:

1. Create a focused fix milestone `M<k> Fix <what>` (next free id, first in `Next`): its
   Plan is the requested changes, its Result is what they asked to see, and mark it a gate
   only if they asked to inspect it again. Each unstarted milestone building on `M<n>` adds
   `M<k>` to its `After:` line (and `Wait-for: M<k>` if they asked to approve the fix
   before continuing). Record user decisions in `.agent/decisions.md`.
2. Accept `M<n>`'s review (Accept steps 1–2) with summary `"changes in M<k>"` and commit
   `docs(review): M<n> changes as M<k>`.
3. Continue with the `milestone` skill so the fix runs first.

## Rework

For an unmerged worktree gate (`Status: review`) only:

1. Turn comments into Plan steps and decisions into `.agent/decisions.md`.
2. Remove the review from `REVIEW.md` (delete if empty) and its `Waiting on you` line,
   set `Status: active`, and commit.
3. Delegate rework on the same branch to `milestone-runner` (`gpt-6.2-astra`, `high`),
   followed by review, evaluator, and a fresh `Write`.

After two rework rounds of the same milestone that do not converge, stop and ask the user
what they want in `REVIEW.md`'s Questions instead of starting a third round alone.
