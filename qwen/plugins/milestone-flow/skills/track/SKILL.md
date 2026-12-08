---
name: track
description: Start a side track, a parallel explorer in its own worktree that tries one question while the user and the main session go on. Use for `/milestone-flow:track <what to explore>`, when the user asks for a second agent to try another direction at the same time. Full tracks (background sessions, Take/Drop) wait for the port — see PORTING.md.
argument-hint: "<what to explore>"
---

# Track

A side track is a question the user wants explored in parallel: how could the scorer see
books merged into an armchair, would another library be faster. It is not a milestone: it
has no id, may end in nothing, and never merges by itself.

Full tracks are background sessions (`--bg`, attach/agents/rm) in a
worktree of their own, reporting in `TRACK.md`, taken or dropped by the main session.
Qwen Code 0.x has no separate-process background sessions (PORTING.md); `start_track.py` and its
tests are kept for that port.

Arguments: $ARGUMENTS

## Until then

1. Settle the question in the user's words, a short slug for it, and the project's data
   not in git the exploration must read (it reads from this checkout, never writes there).
2. Start a background Agent (`run_in_background: true`, `isolation: "worktree"`,
   general-purpose) with the question and the rules below. Its worktree branches from
   the checkout's HEAD, so it sees the code the user works on.
3. Reply in two lines: what explores the question, and that its findings arrive with its
   notice. Then go on with what you were doing. When the notice arrives, read the report
   and put what is worth keeping under the Inbox or a proposed milestone. The board lists
   the track once the agent writes TRACK.md in its worktree; there is no Take or Drop yet.

## Rules for the exploring agent

They travel in its prompt: read untracked data from the main checkout and never write
there; write only in the worktree; no GPU unless told; never push; never edit ROADMAP.md,
INBOX.md, REVIEW.md or `.agent/`; write the report to TRACK.md at the worktree's root and
also return it in the reply (a summary, what was tried with
numbers, a proposed milestone or "nothing worth it").

## Where a track lives (the design kept for the port)

A side track is an open question explored in parallel by a background session in a
worktree of its own (the `milestone-flow:track` skill). It is not a milestone and has no
id. Its worktree is `.qwen/worktrees/track-<slug>` on the branch
`worktree-track-<slug>`, started from the main checkout's HEAD. It reports in `TRACK.md`
at the worktree's root (a summary, what was tried with numbers, a proposed milestone or
"nothing worth it") and never edits ROADMAP.md, INBOX.md, REVIEW.md or `.agent/`. The user
takes it (the proposal becomes a milestone on the branch `feat/<slug>`) or drops it; either
way the report is kept in `.agent/archive/tracks/<slug>.md` and the worktree goes.
