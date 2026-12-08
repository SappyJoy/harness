---
name: track
description: Start a side track — a background subagent in its own git worktree that explores one question while the user and the main session go on, then take or drop what it finds. Use when the user asks for a side track or second agent to explore another direction in parallel, or says "take track <slug>" or "drop track <slug>".
---

# Track

A side track is a question the user wants explored in parallel: how could a scorer see a
different pattern, would another library be faster. It is not a milestone: it has no id,
may end in nothing, and never merges by itself. The main session stays in the user's
checkout. The track runs in its own git worktree at `.agents/worktrees/track-<slug>` on
branch `worktree-track-<slug>`, started from the checkout's current HEAD.

Load the `layout` skill first, unless it is already in this conversation.

## Start

1. Settle three things, asking only for what you cannot read from the project:
   - the **question**, in the user's words, plus what they said about where to look;
   - a short **slug** for it (`scorer-books`);
   - the project's **data not in git** the track must read (read in place from the main
     checkout, never written to). GPU use is off unless the user said the card is free.
2. From the project's main checkout, add `.agents/worktrees/` to `.git/info/exclude` (if
   missing), create the worktree from HEAD:

   ```sh
   git worktree add -b worktree-track-<slug> .agents/worktrees/track-<slug> HEAD
   ```

   Then launch a `self` subagent via `invoke_subagent` whose prompt gives it the
   worktree path, the question, the read-only untracked data paths, the GPU rule, and
   the rules below.
3. Reply in two lines: the track's name and that it reports in
   `.agents/worktrees/track-<slug>/TRACK.md`. Then go on with what you were doing.

## Take

"take track <slug>": read `.agents/worktrees/track-<slug>/TRACK.md` and tell the user
the summary. Then, in the main checkout:

1. Copy `TRACK.md` to `.agent/archive/tracks/<slug>.md`.
2. Remove the worktree while keeping the branch:
   `git worktree remove .agents/worktrees/track-<slug>` (inspect any uncommitted files
   first).
3. `git branch -m worktree-track-<slug> feat/<slug>`: the track's commits are the
   starting point of the milestone. On that branch, `git rm TRACK.md` and commit, so the
   report (kept in the archive) does not reach main with the milestone.
4. Add the proposed milestone to Next in ROADMAP.md and make its file in
   `.agent/milestones/` from the proposal, with `Branch: feat/<slug>` and a Log line
   saying it starts from the track. Give it the next free id, and a gate when it changes
   what the user sees or uses. Commit as `docs(roadmap): …`.

## Drop

"drop track <slug>": copy `TRACK.md` to `.agent/archive/tracks/<slug>.md`, then remove
the worktree (`git worktree remove --force .agents/worktrees/track-<slug>`) and delete
the branch (`git branch -D worktree-track-<slug>`). Commit the archived report as
`docs(roadmap): drop track <slug>`. A track with no `TRACK.md` (stopped early): say so,
and drop it only if the user insists.

## Rules for the track's subagent

Include these in its `invoke_subagent` prompt:
- Work only inside `.agents/worktrees/track-<slug>`. Read untracked data from the main
  checkout without writing there.
- No GPU unless explicitly allowed.
- Never push, never switch the main checkout's branch, never edit `ROADMAP.md`,
  `INBOX.md`, `REVIEW.md`, or `.agent/`.
- Commit progress in the worktree as you go.
- Write `TRACK.md` at the root of the worktree (three-line summary, what was tried with
  numbers, what worked/didn't, and either a proposed milestone in layout format or
  "nothing worth it"), commit it, and report back to the parent session.
