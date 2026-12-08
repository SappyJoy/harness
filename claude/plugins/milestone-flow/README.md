# milestone-flow

A way of working with Claude Code on a project that runs for weeks.

- **You** describe the problem once, steer through `INBOX.md` whenever you like, and
  review only at 🚦 gates, when you have time.
- **Claude** keeps a one-screen `ROADMAP.md`, works through milestones on its own and
  merges them. At a gate it writes a `REVIEW.md` that shows what you can now see or
  try, and goes on with the work that doesn't depend on it.

## Files in your project

| File | For | What's in it |
|---|---|---|
| `ROADMAP.md` | you | what the project is, what's happening now, what waits on you, next milestones, the last three done |
| `INBOX.md` | you and Claude | notes for later. Claude adds them when you ask ("inbox: …"); you edit freely |
| `REVIEW.md` | you | exists only while a review waits for you. A recording of the result if it runs in a terminal (`asciinema play`), what the tests guarantee, what could still be wrong. Answer its questions in your reply or right in the file |
| `briefs/` | you | what `/think` writes: a screen on a problem you thought through, with your assumptions, rival explanations and the options you rejected |
| `notes/` | you | optional: small linked notes on how the project hangs together, its decisions, and what each milestone changed, with diagrams, charts and screenshots. Claude keeps them current; `notes` shows them in the browser, next to the repo's docs |
| `CLAUDE.md` maps | Claude | a root `## Map` and a short file per folder with a role. Each milestone's last step keeps them current; you ask for nothing |
| `.agent/` | Claude | milestone plans, your decisions in force (short, by topic), archive. You don't need to read it |

## Commands

| Command | What it does |
|---|---|
| "what to do?" or `/guide` | Where the project stands, and the one next step for you, with the exact commands |
| `/roadmap <problem>` | Start a project: roadmap, milestones, gates |
| `/roadmap` | Tidy up: archive old milestones, shorten, bring up to date. Also converts an old-style roadmap |
| `/inbox <text>` | Add notes to the Inbox |
| `/inbox` | Go through the Inbox: act on feedback, leave ideas for later |
| `/think <problem>` | Think before you code: Claude interviews you one question at a time (ten at most), checks the unknowns on the web and in your data meanwhile, and writes a brief; a hard choice gets a local page to click through |
| `/notes` | Start notes for a project from its docs; `/notes <topic>` writes one |
| `/milestone` | Work through milestones on its own: branch, build, test, merge, next. At a 🚦 gate it writes the review and goes on with what doesn't wait for it. Each milestone runs in a fresh subagent, so your session stays small |
| `/tour [part]` | A guided tour of about 20 minutes through one part of a project, when you need to know it well: stops that open in your nvim, each with `gd` and `grr` to try and a question for you |
| `/track <what to explore>` | A side track: a background Claude in its own worktree explores one question while you go on; it reports in `TRACK.md`. Then say `take track <slug>` (its proposal joins the roadmap) or `drop track <slug>` |
| `wrap` | Before you `/clear` or close a session: Claude writes what the session found and the repo doesn't hold yet (your decisions, ideas, how things work) where it belongs, commits, and ends with `Safe to /clear.` Claude also writes such findings as they come up; `wrap` catches what's left |
| `/gate` | Write REVIEW.md at a gate. Claude runs it itself; your reply to the review (`M2 ok`, `go`, `later`, or changes) closes it |

## Gates don't stop Claude

At a gate Claude writes the review, merges the milestone and goes on at once with every
milestone that doesn't build on it; those that do wait for your answer. It stops only when
everything left waits for a review, or for something only you can do. Reply `M2 ok` with
any comments when you've tried it, or `go` for every review in the file; say what to change
and it becomes a fix milestone, first in line. `later` keeps a review quietly for later.
With several reviews waiting, REVIEW.md opens with a table of what each one holds back:
start with the one that frees the most.

The review also arrives in the Claude app on your phone, next to the push (when Remote
Control is connected): read it there and reply.

You judge results against what you expect, not designs. Claude picks data models and
file formats itself and says so in the review's rulings. For an experiment, you give a
target once (what you expect, the metrics in order, the limits no option may break):
Claude runs the rounds, keeps the best option by it and the runner-up to switch back to,
and asks you only when the target is reached, two rounds bring nothing, or a trade-off
isn't ranked by it. That review opens with a scoreboard of every round's numbers.

Anything else only you can do (a login, a decision, a publish or anything else that
can't be undone) goes under Waiting on you in ROADMAP.md, with the exact commands. Claude goes on with the work that doesn't need
it, and stops only when nothing else can go on.

## What a start costs

`python3 scripts/start_cost.py [project]` reads a project's transcripts and prints, per
runner, the tokens it started with, what it read before its first edit (skills,
decisions, milestone file, CLAUDE.md, code) and its peak. `/roadmap` Tidy prints it before
converting an old `decisions.md`.

## Model and effort

Claude picks each runner's model and effort from the milestone (docs and plumbing: Sonnet
medium; a new module: high; a new design, data model or unknown bug, or a rework after
a review: Opus high) and tells you which and why in one line. Say `go on sonnet xhigh`,
`go on opus` (effort high) or `go on opus xhigh` to fix them for the whole run. The code review at a gate
always runs on Opus.

## A ceiling for each runner

A runner that runs far past what runners of its model usually take (about three times the
median on this machine, in new tokens or hours of work) is told to finish its step and hand
back; a fresh one goes on from the branch, and Claude says so in one line. Say `go, no
ceiling` or `go, ceiling 2x` to change it for the run. The board's Runners row shows each
runner's share of its ceiling.

## Background sessions

A milestone run in a background session (`a` on the board, `claude --bg`) stays in the
worktree Claude Code gives it and doesn't merge. It ends with the milestone ready to land:
a `📦` row on the board, where `L` merges it, or the next session in your checkout merges
it when it starts. A conflict in code waits for you; the board says which files. At a
gate a background session still stops, with the review in its worktree, and lands once
you reply.

## Steering while Claude works

Edit `INBOX.md` at any time. A hook tells Claude what changed after its next tool
call, including the subagent working on the current milestone. Claude takes your notes into account when the milestone ends; a note that starts
with `!` is read after its current step.

The exact formats are in [skills/layout/SKILL.md](skills/layout/SKILL.md), written
for Claude.
