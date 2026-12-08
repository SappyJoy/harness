---
name: milestone
description: Work through a milestone-flow project's milestones on your own (branch, build, test, review, merge) and go on to the next one; at a 🚦 gate write the review and go on with what doesn't depend on it. Use when the user says go, go ahead, continue, next, start M<n>, or replies to a REVIEW.md.
argument-hint: "[M<n>]"
---

# Milestone

First load the layout contract with the `milestone-flow:layout` skill, unless it's
already in this conversation.

Arguments: $ARGUMENTS (a milestone id, or nothing for the first open milestone in Next)

If the user's message, or an uncommitted edit to REVIEW.md, replies to a review in
REVIEW.md, use the `milestone-flow:gate` skill first: it accepts the review, puts it off
or turns the changes into a fix milestone. Then come back here if the user said to go on.
Reviews nobody has answered yet don't stop you: only the milestones that depend on them
wait (the layout's Depends).

## A fresh context for each milestone

Each milestone runs in its own subagent, the `runner` agent.

- **You are the runner:** do the steps below for the one milestone your task names.
- **You can't start subagents:** do the steps below yourself, one milestone after
  another, until **Stop**.
- **Otherwise** you orchestrate: a runner builds every milestone, however small, and
  this session edits none of its files. First land what worktree sessions handed off
  and handle uncommitted changes, as Start steps 1 and 2 say. If `land.py` says you are a
  worktree session, call enter_worktree now and start the runner right after, telling it
  it works in a worktree session's worktree: it names the branch and does the rest (it
  can't call enter_worktree: **Worktree sessions**). Then, starting with the milestone
  named in the arguments, if any, or else the one Start step 1 picks:

1. Start the runner with the Agent tool: `subagent_type: runner`, and a
   prompt naming the milestone ("Run M4"), plus anything the user said about it. If
   your instructions ask for lines at the end of commit messages, put them in the
   prompt too: a subagent doesn't get those instructions.
   **Model and effort:** one model here (qwen4-max), and 0.x has no per-agent effort:
   the runner inherits this session's model and effort. The user's words win for the
   whole run ("go on xhigh", "go on medium"): they set the session's effort (/effort),
   and the runner follows. Pick who builds by the
   milestone's weight — the runner gives a fresh context and keeps this one clean:

   | The milestone is | Who builds |
   |---|---|
   | docs, plugin text, plumbing, or a plan that extends a settled pattern | the runner |
   | one new module, a small bug with a known cause, a few files | the runner |
   | a new design, format or data model, many modules, or a bug without a known cause | this session |
   | a rework after a review, or a restart of a runner that failed | this session |

   When two rows fit, take the harder. Say the pick and why in one line as you start it,
   and put it in the runner's prompt as a line of its own, whoever chose it:
   `Pick: <runner or session> — <why>`.
   **Ceiling:** a hook tells a runner once when it passes its ceiling (new tokens or hours
   of work, by model: `scripts/ceiling.py`). The user's "go, no ceiling" or "go, ceiling
   2x" goes into every runner's prompt of the run as a line of its own, `Ceiling: none` or
   `Ceiling: 2x`; without one, a `Ceiling:` line in the milestone file counts.
2. While it works, change nothing yourself, because it works in the same files: no
   git commands and no edits. Pass the user's messages to it with send_message. An
   "inbox: …" note goes into INBOX.md as an uncommitted edit, and the runner is told
   about it. A reply to a review (`M<n> ok`, `go`, comments on one) waits until the
   runner reports: then handle it with the gate skill, before the next runner starts.
   Stop the runner if the user says stop.
3. Its report can reach you twice, as its message and as its finished notice. Act on
   it once, and say nothing about the second:
   - **merged**: start a runner for the next milestone Start step 1 picks.
   - **ready**: the milestone is handed off (**Worktree sessions**). Tell the user it
     lands with `L` on the board or at the next session in the checkout, and stop: the
     next milestone needs main with this one.
   - **gate**: the runner wrote a gate's review and merged the milestone. Send a push
     first, if you have a `PushNotification` tool (ToolSearch loads it if it is listed
     as deferred): `<project>: M<n> <Title> is ready for your review`; then REVIEW.md and
     its images as the gate skill's "On the phone" says (your own worktree's, in a
     worktree session). Tell the user what to look at first in REVIEW.md, its
     questions and what waits for it, in three to five lines, and go on: start a runner
     for the next milestone Start step 1 picks. In a worktree session the runner
     stopped at the review unmerged: stop too.
   - **waiting on a job**: its `Job:` line names the PID and the log of a job that still
     runs. Run `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/job_wait.py <PID> <log>` as a
     background run_shell_command and change nothing while it waits. When its notice says the job ended,
     resume the same runner with send_message: "Job <PID> ended; its last lines: … Go on
     with M<n>." Its next report counts like any other. If the notice says the wait was
     killed and `kill -0 <PID>` says the job still runs, start the wait again. If the
     runner can't be reached, start a new one: "Continue M<n> on its branch; job <PID>
     ended, its last lines: …".
   - **waiting on you**: a `(you)` step blocks the milestone, and its line is under
     Waiting on you. Start the next milestone that doesn't depend on it; stop when
     none is left.
   - **over its ceiling**: the runner passed its ceiling, committed, and logged where the
     milestone stands. Say so in one line and start a new runner with the same pick: "Continue M<n> on its branch;
     the last runner passed its ceiling and left: …". When the runner that passed it was
     already such a restart, raise the ceiling yourself: double the milestone file's
     `Ceiling:` (write `Ceiling: 2x` when it has none), log the raise in its Log, and start
     the next restart with the new `Ceiling:` line in its prompt. Never ask the user about
     a ceiling — the question pauses overnight runs (decision, 2026-11-18).
   - **needs the user**: ask the question. If the runner is still there, send it the
     answer with send_message. Otherwise record the answer as a dated bullet in `.agent/decisions.md`,
     remove the milestone's "Qwen waits for it" line, commit, and start a new
     runner: "Continue M4 on its branch; the user answered: …".
   - **anything else** (an error, no Status line, a stopped runner): read `git
     status` and the milestone file, tell the user where the milestone stands, and
     stop.

Stop as **Stop** below says, and report the runners' results in a few lines.

## 1. Start

1. Land what worktree sessions handed off first, with `land.py` (**Worktree
   sessions**); it refuses in a worktree or a worktree session, and you go on. Pick
   the milestone: the first in Next that doesn't wait (it depends on no review in
   REVIEW.md, by the layout's Depends, and its `After:` names no milestone that isn't
   done). When every milestone left waits, Stop.
   Read its file, ROADMAP.md and `.agent/decisions.md` whole.
2. Uncommitted changes: INBOX.md edits are the user's notes, so sort them now (Sort,
   in the `milestone-flow:inbox` skill). REVIEW.md edits are the user's reply to a
   review: handle them with the `milestone-flow:gate` skill. Any other uncommitted
   change isn't yours: stop and ask.
3. Create the branch named in the file from main, or switch to it if it exists (the
   milestone was started before); a worktree session does it in its worktree
   (**Worktree sessions**). Set `Status: active`, update Now in ROADMAP.md, add your prompt's
   `Pick:` line to the Log (`- <date>: runner on <model> (session effort) — <why>`) unless the Log
   has that line, commit.
4. **Gate:** before the first Build commit, unless the file has `## Checks`, start the
   `evaluator` agent (foreground) with "Plan checks for M<n>", its file and
   branch. Write its table into the file as `## Checks`, after Result. For a row whose Needs
   isn't `nothing`, reword its Result line (a ruling) or add the Plan step it names. Commit
   this on its own, before any code.

## 2. Build

- Tick each Plan step when it's done, and commit each logical change on its own, in
  the project's commit style. Before each commit, run quick tests of what it touches,
  not the full suites: they run once, in Check.
- When the goal and plan don't settle a question, decide it yourself and log it as a
  ruling (the layout's rule). Stop for a question only when every answer would be a
  guess. An `UNKNOWN` in the brief the Goal links to (`briefs/`) that this milestone's
  plan depends on is one: put it under Waiting on you, never invent the answer; the
  others don't stop you.
- **A long job** (a trial, a build, a training run): start it in the background with
  its output in a log file, and wait on it with a background run_shell_command whose notice brings you
  back: `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/job_wait.py <PID> <log>` (it ends with
  the job and prints the log's last lines). The PID is the job's own (have it write `$$`
  to a file), not `$!` of a wrapper that exits at once, like `setsid`. Not with a Monitor
  alone: a runner that ends its turn with only a Monitor running is asked for its report
  at once. If the notice says the wait was killed (Qwen Code stops background tasks
  when memory runs low) and `kill -0 <PID>` says the job still runs, start the wait
  again. A runner that has to end while its job runs reports `Status: waiting on a job`
  with the PID and the log.
- An Inbox note starting with `!`: handle it after your current step (Sort rules).
  Other new notes wait for step 4.
- When the work shows the plan is wrong, change the plan and log why.
- A step marked `(you)`: list it under Waiting on you as the layout's `(you)` rule says,
  commit, and go on. When the user says it's done or ticks it in ROADMAP.md, tick it in
  the Plan and remove its line. If nothing else can go on without it, stop.

## 3. Check

1. Run the project's full test suites and linters, on the branch's last commit, through
   `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/suites.py <command>`: it records the
   commit when the command passes, and a hook refuses a runner's "done" without that
   record. All pass. When the branch changes a skill or agent text (`git diff --name-only
   main...HEAD`) and the project's AGENTS.md names skill tests, run them too, once, the
   cases it says: they are paid sessions. A failing case is a failing test.
2. **Gate:** however small the diff, start the review for bugs: a subagent in the
   background (Agent tool, `run_in_background`, a general-purpose agent at this
   session's model and effort) that reviews `<base>...<commit>` for bugs and returns
   its findings. It covers every milestone since the previous gate: `<base>`
   is the last commit that added a gate's file (`# M<n> 🚦` heading) to
   `.agent/archive/`, or with none there, the one that added `.agent/README.md`
   (`git log -1 --diff-filter=A --format=%H main -- <files>`). `<commit>` is the
   commit from step 1. Name both: you go on committing while it runs. If you
   can't start a subagent, do the review yourself after step 4.
   **Not a gate:** no code review; the next gate's review covers this milestone.
3. While it runs, use the result the way the user would: run the commands, open the
   pages (with Playwright if it's available), read the output. Fix what the user
   would trip over. Every run uses throwaway data: point the program at a temporary
   location (an environment variable, a flag, a temp dir), never at the user's real
   data, config or installed tools. If the program has no such option, add one first.
4. Check every line of the milestone's Result. If one can't hold, say why in the Log,
   and in REVIEW.md if it's a gate. If one needs a `(you)` step that's still open,
   stop after step 7.
5. At a gate, wait for the review's report, and never finish or report without it.
   With nothing left to do meanwhile, start a background `sleep` of at most 4 minutes
   (not a Monitor alone, see A long job): its notice brings you back. Never wait in a foreground loop (a call that
   runs to the timeout rebuilds the prompt cache).
   Fix real findings; log the ones you dismiss, and why.
6. **Gate:** after the code review's findings are handled, start the `evaluator`
   agent (fresh context, foreground) with the milestone id, its branch and `<base>`. It
   runs the planned checks, and its table marks each Result line. A `fail` or `not checked` that you can fix or run
   yourself sends you back to work, once; then run the evaluator again. What the second
   run still marks `fail` or `not checked` goes into REVIEW.md as an open item for the
   user, under "What could still be wrong", with the evaluator's evidence. Put its table
   in the review's "Try it" or "What the tests guarantee" only for lines that pass.
   If you can't start a subagent, say in the review that no evaluator ran.
7. Fixes since step 1 get quick tests, like any commit. If a review ran and they
   changed code, review their diff (`<step 1 commit>..HEAD`) the same way, once, wait for it, and fix
   what it finds without another review. Then run the full suites once more, so the
   commit you merge has passed them.

## 4. Finish

1. Sort the Inbox (Sort rules), so notes written during the work count.
2. **AGENTS.md maps:** if the root AGENTS.md has a `## Map` section, bring the root map
   and the AGENTS.md files of the folders the branch changed (`git diff --stat
   main...HEAD`) in line with the code, by the layout's AGENTS.md maps rules, on the
   branch; leave a file alone whose folder's facts didn't change. Commit as
   `docs(agents): M<n>`.
3. **Project notes:** if `notes/index.md` exists, update the notes with the
   `milestone-flow:notes` skill (Update), on the branch.
4. **Gate:** write REVIEW.md with the `milestone-flow:gate` skill (Write): it merges the
   milestone, and you go on with the next one Start step 1 picks; a runner reports
   `gate`. A worktree session stops at the review instead.
5. **Not a gate:** set `Status: done`, `git mv` the file to `.agent/archive/`, move its
   line in ROADMAP.md to Done recently (keep three), update Now, and commit. Merge
   the branch into main the way the project usually merges (fast-forward when its
   history is linear), delete the branch, and go on with the next milestone. A
   worktree session hands off instead of merging, and stops (**Worktree sessions**).

## Worktree sessions

A session may work in a worktree (the enter_worktree tool, or an Agent call with
`isolation: "worktree"`, which makes the agent its own `.qwen/worktrees/agent-<id>`
worktree). 0.x has no separate-process background sessions (`--bg`): a worktree
session hands its branch off with the Ready-to-land trailer, and the session in the
checkout lands it with `land.py`.

- **In a worktree:** before the first edit, call enter_worktree unless you are in
  a worktree already. In the worktree, give its branch the
  milestone's name and main's commits (Qwen Code may start it from the remote's main):
  `git branch -m <branch>`, then `git merge --ff-only main`, two calls, or
  `git switch <branch>` for a branch that exists; when a runner builds the milestone, the runner does this. Call exit_worktree only if
  the user asks, make no worktree of your own, and run git only in this worktree.
- **Commands Qwen Code can check:** it can check each command of a session in a worktree
  before running it and refuse one it can't show stays in that worktree. Write plain
  commands from the start:
  - files: the edit and write_file tools, also to append to a log or a milestone file, not
    `>>`, `printf` or `sed -i`;
  - git: one command per call, with no `&&`, `;`, pipe or `$(…)` around it, and no wrapper
    such as updating a local config repository;
  - no environment assignment in front of a command (`HOME=… cmd`); a command that needs
    another environment, or several steps, goes into a script file written with write_file and
    run with `sh <file>` (not `sh -x`).

  If a command is refused anyway, write the same step another of these plain ways, and put
  what was refused in the milestone's Log. If that is refused too, stop and say so.
- **Starting a runner** or any subagent that edits: call enter_worktree first, yourself,
  or start the agent with `isolation: "worktree"`. A runner you start inside your
  worktree works in it.
- **Hand-off:** where Finish or the gate's Accept
  would merge, do everything else, give the last commit the trailer
  `git commit --trailer "Ready-to-land: M<n>"`, and stop; a runner reports `Status: ready`.
  The checkout lands the branch (below).
- **Landing, in the checkout:** `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/land.py`
  lands ready branches: it rebases each on main in its
  worktree, fast-forwards main, removes the worktree and
  deletes the branch. A worktree whose session is still alive is left alone — 0.x has no
  CLI to stop another session, so close that session first (the board shows it). A conflict changes nothing and names the files: in ROADMAP.md or
  `.agent/` only, rebase that worktree on main yourself keeping both sides' changes, then
  run it again; in code, put it under Waiting on you for the user.

## Stop

Stop, and report in a few lines, when:

- every milestone left in Next waits for a review (Start step 1): name the reviews that
  hold them back, the one that frees the most first;
- a gate's review is written in a worktree session;
- Next is empty: say so, and name the Inbox ideas you'd schedule next;
- you need the user: a question only they can answer, a `(you)` step the work can't
  go on without, or an action that is destructive, irreversible or reaches outside
  the project. Leave the milestone active, put it under Waiting on you ending in
  "Qwen waits for it", and put the question at the top of your reply.

End every report with the lines under Waiting on you, if there are any.
