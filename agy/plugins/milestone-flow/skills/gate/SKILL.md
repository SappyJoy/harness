---
name: gate
description: Review gates in a milestone-flow project. Stacks a review into REVIEW.md when a 🚦 milestone finishes, squash-merges it to main, and continues non-blocked milestones; handles user replies (accept, `later`, or changes as a fix milestone). Use when a gate milestone is done, or when the user replies to a review in REVIEW.md ("M<n> ok", "reviewed, go", "later", or change requests).
---

# Gate

First load the layout contract with the `milestone-flow:layout` skill, unless it's
already in this conversation.

Pick the mode:

- **Write**: the current milestone is a gate and its work is finished.
- **Accept**: the user accepts (go, ok, `M<n> ok`, looks good), with or without
  comments.
- **Later**: the user will look later (later, not now, busy).
- **Changes**: the user wants changes in a milestone they reviewed (Rework, for one
  not merged yet).

A reply covers every review in REVIEW.md: a plain `go` accepts them all, "M<n> ok"
accepts one at any time, and "go, M<n> later" keeps one for later.

## REVIEW.md

Exists only while one or more reviews wait for the user. It is a composed, stacked file:
one `# Review: M<n> 🚦 <Title>` section per waiting gate separated by `---`, newest
first; with two or more waiting reviews, it opens with a `# Reviews waiting` summary
table at the top (Write). Screenshots and other files a review links to live in
`.agent/review/M<n>/`.

- **Waiting:** the agent stacked its review in REVIEW.md, squash-merged the milestone into
  `main`, and kept going with Next (including `After:` dependents; only `Wait-for:`
  dependents wait).
- **Put off:** the user replied `later`; a `Put off` line under its title keeps it quiet.
  Any `Wait-for:` dependents still wait.
- **Unmerged:** a background session's gate (`Status: review`): the session stopped
  with the review in its worktree, and the reply hands the milestone off.

A review should take the user five minutes. It answers three questions without the
transcript: what changed, what proves it, and what could still be wrong.

The user may answer right in REVIEW.md: uncommitted edits to it are their reply, as
binding as a chat message.

## Write

One or two screens, in this shape:

```markdown
# Review: M<n> 🚦 <Title>

## Scoreboard

<Only for work a target decided (Scoreboard below).>

## Try it

<For a CLI or TUI result, first its recorded demo: the line
`asciinema play .agent/review/M<n>/<name>.cast`, and what the recording shows, a line
each. Then the commands to run or pages to open, each followed by what the user will see:
real output, trimmed; screenshots linked from .agent/review/M<n>/.>

## What changed for you

<Optional: two to five bullets, in the user's terms, for what Try it doesn't show.>
<In a project with notes: a link to the milestone's journal note by its file name,
which can differ from the milestone's title, with the path in angle brackets for its
spaces, like [M9 WM and DE tour](<notes/journal/M9 WM and DE tour.md>); and that
`notes` shows it in the browser, with the demo as a GIF.>
<In a project with book/: if Finish wrote a human-facing post in `book/posts/`, link it
like [Title](book/posts/NNN-slug.md).>

## What the tests guarantee

<One plain sentence per test or group of tests: what holds for the user, not how it is
checked. Then the test command and how many tests pass.>

## What could still be wrong

<Short bullets: what wasn't tried, which Result lines rest on your own judgment or a
look instead of a test, and what the tests can't see.>

## Size of the change

<Table: part of the project (module or directory) | lines added and removed.>

## Rulings you might overturn

<The two to five rulings since the last gate that matter most, one line each. End
with: All rulings are in the milestones' Logs.>

## Inbox notes I acted on

<One line per note. Leave the section out if there are none.>

## Questions

<Numbered; only decisions that need the user; five at most. Leave out if none.>

## When you reply

M<n> is squash-merged to `main`; I went on with <Next, or "nothing left in Next">. <If any milestone declares Wait-for: M<n>: <M<k>, …> wait for your answer. | Nothing is blocked on this review.> Reply `M<n> ok` with any comments; changes you ask for become a fix milestone. `later` keeps this review here, quietly.
<If other reviews are in the file: `go` accepts them all; `go, M<n> later` keeps one.>
```

- Run every command you list, and paste its real output. For a page, serve it over HTTP
  (`http://127.0.0.1:<port>/`, never `file://`), open it with Playwright MCP, save
  screenshots under `.agent/review/M<n>/` (inside the workspace — never
  `brain/<id>/scratch/`), inspect them with `read_file`, and link them.
- Demo, for a result that is a CLI or a TUI (a page gets a screenshot): write a
  script for it, `.agent/review/M<n>/<name>.demo.sh`, and record it. The base
  directory is the folder this file is in:

  ```sh
  sh <base directory>/demo.sh rec .agent/review/M<n>/<name>.cast .agent/review/M<n>/<name>.demo.sh [COLSxROWS]
  sh <base directory>/demo.sh gif .agent/review/M<n>/<name>.cast notes/assets/<name>.gif
  ```

  The cast plays in any terminal, over ssh, tmux and nvim. The GIF (under 2 MB) is for
  the notes site: make it only in a project with notes, and embed it in the
  milestone's journal note as `![[<name>.gif]]` (commit `docs(notes): M<n> demo`, after
  the notes check passes). The script runs in a terminal of the size you give
  (default 100x30; a TUI must fit it) and is recorded as it runs:
  - a CLI: the commands, each `echo`ed first, with `sleep 1` between them;
  - a TUI: start it in a private tmux server (`tmux -L demo -f $tmp/tmux.conf
    new-session -d -x 100 -y 28 CMD`; the config has `set -g status off` and `set -sg
    escape-time 0`), send keys from a background subshell with `tmux send-keys` and
    `sleep` (0.1 s between letters looks like typing; send Escape alone and pause),
    and end with `exec env -u TMUX tmux -L demo attach`;
  - throwaway data only: temp dirs through environment variables, never the user's
    data or config, and nothing private on the screen;
  - 20 to 60 seconds. Look at it once before you link it: make the GIF (in a temp
    folder where there are no notes) and read a contact sheet of it
    (`ffmpeg -i x.gif -vf fps=1/3,scale=500:-1,tile=3x4 -frames:v 1 sheet.png`).
- Tests guarantee: from the tests the milestones since the last gate added or changed
  (`git diff <base>...HEAD -- <test files>`, the `<base>` of step 2 of Check in the
  `milestone-flow:milestone` skill). A test you can't put in a plain sentence checks nothing the user can see:
  leave it out. Each Result line that no test covers goes under "What could still be
  wrong".
- Could still be wrong: honest, not reassuring; "Nothing" is never the answer. If Check step
  2's 3-slice `deep_review_workflow.py` (`inherit` / `Neon XHigh`, bounded noise-filtered
  diffs `-U6`, `<=350` lines / `<=4` files per chunk, `420s` per-slice timeout guard across
  3 read-only lenses: `logic_state_edge_cases`, `live_env_io_integration`,
  `invariants_security_verification`, over `<base>...<commit>`) fell back to single-pass
  `milestone-reviewer`, timed out a slice, or omitted files under its diff budget cap
  (`omitted_files`), state that here explicitly.
  - **On-demand deep audit (outside a gate):** invoke
    `run_workflow(ScriptPath="<plugin_root>/scripts/deep_review_workflow.py", Args={"diff_range": "<base>..<head>", "model": "inherit"}, Description="On-demand 3-slice audit of <range>")`,
    or use the zero-token CLI helper:
    `python3 <plugin_root>/scripts/deep_review.py prepare --repo <path> --range <base>..<head> --out <tmp>`
    and `python3 <plugin_root>/scripts/deep_review.py dedupe --input <raw.json> --out <tmp>`.
- Size: group `git diff --numstat main...HEAD` by module or top-level directory,
  not by file.
- Rulings: the `(ruling)` lines the milestones' Logs gained since the previous gate
  (`git diff <base>...HEAD -- .agent/milestones ':(glob).agent/archive/M*.md' | grep '^+.*(ruling)'`,
  the `<base>` of step 2 of Check).
- Write about results, not code. No file lists unless the user needs them.
- **Scoreboard**, first in the review of work the project's target decided (layout,
  Target), over the rounds since the previous gate:

  ```markdown
  ## Scoreboard

  Target: <expects …; metrics in order; hard limits>, from `.agent/decisions.md`.

  | Round | Option | <metric 1> | <metric 2> | Limits |
  |---|---|---|---|---|
  | M4 | <baseline> | <number> | <number> | kept |
  | M5 | <option A> | <number> | <number> | kept |
  | M5 | <option B> | <number> | <number> | <which one it broke> |

  Chosen: <option> (M<n>). Runner-up: <option>, back with <the setting or tag>.
  Next: <the next round, or why this is a gate: the target reached, two rounds with no
  gain, a trade-off the target doesn't rank>.
  ```

  The numbers are the ones the rulings in the Logs give; each round's real output, not
  rounded into agreement.
- Uncommitted edits to REVIEW.md are the user's reply to the reviews in it: handle it
  first (Accept, Later or Changes), then write.
- If REVIEW.md already holds reviews, compose the new one at the top separated by
  `---`, keeping existing reviews intact below. With two or more, the file opens with
  this summary table, rewritten whenever a review comes or goes:

  ```markdown
  # Reviews waiting

  | Review | Holds back |
  |---|---|
  | M5 🚦 <Title> | M8 (`Wait-for: M5`) |
  | M7 🚦 <Title> | nothing |

  <If any review holds milestones back: Start with M5: it frees the most. | All merged; nothing is blocked.> `go` accepts them all, `M5 ok` accepts one.
  ```

  "Holds back": only the milestones in Next blocked by `Wait-for:` on this review
  (directly or through `After:`/`Wait-for:`), or an unmerged worktree gate; usually
  `nothing`. Order any review that holds milestones back first (most freed first),
  then newest first.

Then, at once, without waiting for the user:

1. Under Waiting on you, add `- [ ] Review M<n> — in REVIEW.md; <M<k>, … wait for it (Wait-for) |
   nothing waits for it>`, and note in the milestone's Log that its review is stacked in
   REVIEW.md and work continued.
2. Not in a separate worktree: set `Status: done` and `git mv` the file to
   `.agent/archive/`. In ROADMAP.md, move the milestone to Done recently (keep three),
   and say in Now which reviews sit in REVIEW.md and what runs next. Commit Finish and
   review changes once on the branch, then squash-merge the branch into `main` as one
   clean commit (`git checkout main && git merge --squash <branch> && git commit -m
   "<type>(<scope>): <summary>"`) and delete the branch (`git branch -D <branch>`).
3. Tell the user in three to five lines what to look at first, the questions, and whether
   anything waits for it (`Wait-for:`). Then carry on with the `milestone` skill: its
   Start picks the next unblocked milestone (including `After: M<n>` dependents). A
   runner reports `Status: gate` instead.

**In a separate worktree** stop at the review instead: set `Status: review`, add
`- [ ] Review M<n> — in <its worktree>/REVIEW.md; waits for it` under Waiting on
you, commit as `docs(review): …` on the milestone branch, and reply with step 3's lines
and the path of REVIEW.md.

## Accept

First, uncommitted changes other than INBOX.md and REVIEW.md aren't yours: stop and
ask the user what they are, before you commit or merge anything.

For each review the reply accepts:

1. Sort the user's comments, from chat, from their edits to REVIEW.md
   (`git diff HEAD -- REVIEW.md`) and from new Inbox notes, by the Inbox Sort rules.
   Each answer to a question becomes a dated bullet in `.agent/decisions.md`, edited in
   place where it replaces one. Changes they ask for in the milestone: Changes below.
2. Move the review from REVIEW.md to the end of the milestone file under
   `## Review`, starting with `Accepted <date>.` and a one-line summary of the
   user's comments. Move `.agent/review/M<n>/` to `.agent/archive/M<n>-review/` and
   fix the links. Remove its line from Waiting on you and its `---` divider if any.
   Rewrite the `# Reviews waiting` table, drop it when one review is left, and delete
   REVIEW.md if none is.
3. An unmerged milestone (a background session's gate): set `Status: done` and `git mv`
   the file to `.agent/archive/`. In ROADMAP.md, move the milestone to Done recently
   (keep three). A merged review's milestone file is already in the archive. Either
   way, update Now and commit as `docs(review): accept M<n>`.
4. An unmerged milestone: squash-merge the branch into `main` as one clean commit
   (`git checkout main && git merge --squash <branch> && git commit -m
   "<type>(<scope>): <summary>"`) and delete the branch (`git branch -D <branch>`). A
   background session hands off instead, and stops.
5. Any milestones blocked by `Wait-for: M<n>` (or the unmerged branch) can start now.
   If the user said go or continue, carry on with the `milestone-flow:milestone` skill.

## Later

1. Check for uncommitted changes as Accept says, then sort any comments, as in Accept
   step 1.
2. Under the review's title in REVIEW.md, add `Put off <date>: try it when you can,
   then reply "M<n> ok", with any comments.` Note it in the milestone's Log. An
   unmerged milestone: also Accept steps 3 to 5, and change its Waiting on you line to
   `- [ ] Review M<n> — in REVIEW.md; …` as Write's step 1 says.
3. Commit as `docs(review): put off M<n>`, and carry on with the
   `milestone-flow:milestone` skill.

## Changes

The user wants changes in a merged milestone:

1. Turn their comments into a fix milestone, `M<k> Fix <what>` with the next free id,
   first in Next: its Plan the changes, its Result what they asked to see, a gate only
   if they asked to see it again. Each unstarted milestone that builds on `M<n>` adds
   `M<k>` to its `After:` line, made if it has none (`After: M<n>, M<k>`), so `M<k>`
   merges before it (and `Wait-for: M<k>` if `M<k>` is a gate they asked to approve
   before continuing). Their decisions become bullets in `.agent/decisions.md` (edited
   in place).
2. Accept M<n>'s review (Accept steps 1 and 2) with the summary "changes in M<k>", and
   commit as `docs(review): M<n> changes as M<k>`.
3. Carry on with the `milestone-flow:milestone` skill: the fix comes first.

An unmerged milestone (a background session's gate) is reworked on its branch instead:
Rework below.

## Rework

For an unmerged milestone only (`Status: review`, a background session's gate).

1. Turn the user's comments (chat, REVIEW.md edits, Inbox) into steps in the
   milestone's Plan, and their decisions into bullets in
   `.agent/decisions.md` (edited in place).
2. Remove the review from REVIEW.md (and the file if nothing is left) and its line
   from Waiting on you. Set `Status: active` and commit.
3. Do the work on the same branch the way the `milestone-flow:milestone` skill does:
   in a runner ("Rework M4 on its branch: …") when this session orchestrates,
   otherwise its steps 2 to 4 yourself. Either way it ends with a new review (Write
   mode) and a stop.

After two rework rounds of the same milestone that don't converge (the user asks for
the same thing again, or the evaluator marks the same line again), stop and ask the user
what they want, in REVIEW.md's Questions; don't start a third round alone.
