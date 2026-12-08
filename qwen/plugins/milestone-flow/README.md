# milestone-flow

> Ported from the Claude Code toolkit through the qwen-preview mirror for
> Qwen Code 0.x (the stable `qwen`). What changed and what waits:
> [PORTING.md](PORTING.md).

A way of working with Qwen Code on a project that runs for weeks.

- **You** describe the problem once, steer through `INBOX.md` whenever you like, and
  review only at 🚦 gates, when you have time.
- **Qwen** keeps a one-screen `ROADMAP.md`, works through milestones on its own and
  merges them. At a gate it writes a `REVIEW.md` that shows what you can now see or
  try, and goes on with the work that doesn't depend on it.

## Files in your project

| File | For | What's in it |
|---|---|---|
| `ROADMAP.md` | you | what the project is, what's happening now, what waits on you, next milestones, the last three done |
| `INBOX.md` | you and Qwen | notes for later. Qwen adds them when you ask ("inbox: …"); you edit freely |
| `REVIEW.md` | you | exists only while a review waits for you. A recording of the result if it runs in a terminal (`asciinema play`), what the tests guarantee, what could still be wrong. Answer its questions in your reply or right in the file |
| `briefs/` | you | what `/think` writes: a screen on a problem you thought through, with your assumptions, rival explanations and the options you rejected |
| `notes/` | you | optional: small linked notes on how the project hangs together, its decisions, and what each milestone changed, with diagrams, charts and screenshots. Qwen keeps them current; `notes` shows them in the browser, next to the repo's docs |
| `AGENTS.md` maps | Qwen | a root `## Map` and a short file per folder with a role. Each milestone's last step keeps them current; you ask for nothing |
| `.agent/` | Qwen | milestone plans, your decisions in force (short, by topic), archive. You don't need to read it |

## Commands

| Command | What it does |
|---|---|
| "what to do?" or `/guide` | Where the project stands, and the one next step for you, with the exact commands |
| `/roadmap <problem>` | Start a project: roadmap, milestones, gates |
| `/roadmap` | Tidy up: archive old milestones, shorten, bring up to date. Also converts an old-style roadmap |
| `/inbox <text>` | Add notes to the Inbox |
| `/inbox` | Go through the Inbox: act on feedback, leave ideas for later |
| `/think <problem>` | Think before you code: Qwen interviews you one question at a time (ten at most), checks the unknowns on the web and in your data meanwhile, and writes a brief; a hard choice gets a local page to click through |
| `/notes` | Start notes for a project from its docs; `/notes <topic>` writes one |
| `/milestone` | Work through milestones on its own: branch, build, test, merge, next. At a 🚦 gate it writes the review and goes on with what doesn't wait for it. Each milestone runs in a fresh subagent, so your session stays small |
| `/tour [part]` | A guided tour of about 20 minutes through one part of a project, when you need to know it well: stops that open in your nvim, each with `gd` and `grr` to try and a question for you |
| `/track <what to explore>` | A side track: a background Qwen in its own worktree explores one question while you go on; it reports in `TRACK.md` and the board lists it. Take/Drop wait for the full port (PORTING.md) — put what's worth keeping in the Inbox or a milestone yourself |
| `wrap` | Before you `/clear` or close a session: Qwen writes what the session found and the repo doesn't hold yet (your decisions, ideas, how things work) where it belongs, commits, and ends with `Safe to /clear.` Qwen also writes such findings as they come up; `wrap` catches what's left |
| `/gate` | Write REVIEW.md at a gate. Qwen runs it itself; your reply to the review (`M2 ok`, `go`, `later`, or changes) closes it |

## Gates don't stop Qwen

At a gate Qwen writes the review, merges the milestone and goes on at once with every
milestone that doesn't build on it; those that do wait for your answer. It stops only when
everything left waits for a review, or for something only you can do. Reply `M2 ok` with
any comments when you've tried it, or `go` for every review in the file; say what to change
and it becomes a fix milestone, first in line. `later` keeps a review quietly for later.
With several reviews waiting, REVIEW.md opens with a table of what each one holds back:
start with the one that frees the most.

The review stays in REVIEW.md and the chat in this mirror: the phone path (the
Happy "Milestone reviews" session) waits for the remote-control milestone
(PORTING.md).

You judge results against what you expect, not designs. Qwen picks data models and
file formats itself and says so in the review's rulings. For an experiment, you give a
target once (what you expect, the metrics in order, the limits no option may break):
Qwen runs the rounds, keeps the best option by it and the runner-up to switch back to,
and asks you only when the target is reached, two rounds bring nothing, or a trade-off
isn't ranked by it. That review opens with a scoreboard of every round's numbers.

Anything else only you can do (a login, a decision, a publish or anything else that
can't be undone) goes under Waiting on you in ROADMAP.md, with the exact commands. Qwen goes on with the work that doesn't need
it, and stops only when nothing else can go on.

## What a start costs

`python3 scripts/start_cost.py [project]` reads a project's transcripts and prints, per
runner, the tokens it started with, what it read before its first edit (skills,
decisions, milestone file, AGENTS.md, code) and its peak. `/roadmap` Tidy prints it before
converting an old `decisions.md`.

## Model and effort

One model here (qwen4-max), and 0.x has no per-agent effort: a runner inherits the
session's model and effort. Qwen picks who builds from the milestone (docs and
plumbing: the runner, for a fresh context; a new design, data model or unknown bug,
or a rework after a review: this session) and tells you which and why in one line.
Say `go on xhigh` or `go on medium` to set the session's effort (/effort) for the
whole run; the runners follow. The code review at a gate is a background
general-purpose agent at the session's model and effort.

## A ceiling for each runner

A runner that runs far past what runners of its model usually take (about three times the
median on this machine, in new tokens or hours of work) is told to finish its step and hand
back; a fresh one goes on from the branch, and Qwen says so in one line. A restart that
passes its ceiling too gets a doubled ceiling and goes on; Qwen never asks about a ceiling.
Say `go, no ceiling` or `go, ceiling 2x` to change it for the run. The board's Runners row
shows each runner's share of its ceiling.

## Worktree sessions and landing

A milestone run in a worktree session (the enter_worktree tool, or an agent with
`isolation: "worktree"`) doesn't merge. It ends with the milestone ready to land:
a `📦` row on the board, where `L` lands it (`land.py`: rebase on main,
fast-forward, remove the worktree), or the next session in your checkout lands it
when it starts. A worktree whose session is still alive waits for you to close it
first. A conflict in code waits for you; the board says which files. At a gate a
worktree session still stops, with the review in its worktree, and lands once you
reply. Separate-process background sessions (`--bg`) wait for the build
(PORTING.md).

## Steering while Qwen works

Edit `INBOX.md` at any time. A hook tells Qwen what changed after its next tool
call, including the subagent working on the current milestone. Qwen takes your notes into account when the milestone ends; a note that starts
with `!` is read after its current step.

The exact formats are in [skills/layout/SKILL.md](skills/layout/SKILL.md), written
for Qwen.
