---
name: track
description: Start a side track — an isolated background Codex session in its own git worktree that explores one question while the main session goes on, then take or drop what it finds. Use when the user asks for a side track or parallel exploration, or says "take track <slug>" or "drop track <slug>".
---

# Side track

A side track explores one bounded question in parallel without touching the main
checkout. It is not a milestone: it has no ID, may end in nothing, and never merges by
itself. It runs in its own Git worktree at `.agents/worktrees/track-<slug>` on branch
`worktree-track-<slug>` from the main checkout's `HEAD`.

First load the [layout reference](../../references/layout.md) (via the `layout` skill),
unless it is already in this conversation.

## Start

1. Settle three things (asking only for what you cannot read from the project):
   - the **question** in the user's words and where to look;
   - a short **slug** (`scorer-books`);
   - any untracked **project data** the track must read (read-only from main checkout).
     GPU use is off unless the user explicitly allowed it.
2. From the main checkout, add `.agents/worktrees/` to `.git/info/exclude` if missing and
   create the worktree:

   ```sh
   git worktree add -b worktree-track-<slug> .agents/worktrees/track-<slug> HEAD
   ```

   Launch a background Codex session in that worktree (`codex exec -C .agents/worktrees/track-<slug> --sandbox workspace-write <prompt>`
   in a persistent shell, or a subagent assigned strictly to that worktree —
   `orchestrator_guard.py` permits edits confined to its own `track-<slug>` worktree while
   still blocking escapes to the main checkout or sibling tracks) passing the rules below.
   Record the worktree path and session ID in `INBOX.md` or the active Log if helpful.
3. Reply in two lines naming the track and `.agents/worktrees/track-<slug>/TRACK.md`,
   then continue main work. (If background execution is unavailable, run sequentially in
   the worktree and state so.)

## Take

On `"take track <slug>"`: read `.agents/worktrees/track-<slug>/TRACK.md` and summarize it
for the user. Then in the main checkout:

1. Copy `TRACK.md` to `.agent/archive/tracks/<slug>.md`.
2. Inspect uncommitted files in the worktree, then remove the worktree while keeping its
   branch: `git worktree remove .agents/worktrees/track-<slug>`.
3. Rename the branch: `git branch -m worktree-track-<slug> feat/<slug>`. On that branch,
   `git rm TRACK.md` and commit so the archived report does not reach `main`.
4. Add the proposed milestone to `Next` in `ROADMAP.md` and write its `.agent/milestones/`
   file (`Branch: feat/<slug>`, Log note linking the track, next free ID, gate if user-
   visible). Commit as `docs(roadmap): take track <slug>`.

## Drop

On `"drop track <slug>"`: if `TRACK.md` is missing (stopped early), say so and drop only
if the user confirms. Otherwise copy `TRACK.md` to `.agent/archive/tracks/<slug>.md`,
ensure its background session has stopped, remove the worktree
(`git worktree remove --force .agents/worktrees/track-<slug>`), delete the branch
(`git branch -D worktree-track-<slug>`), and commit as `docs(roadmap): drop track <slug>`.

## Rules for the track's session

Include these in the track prompt:

- Work strictly inside `.agents/worktrees/track-<slug>`. Read untracked data from the
  main checkout read-only.
- No GPU unless explicitly allowed (and use `heavy -g` when allowed and installed).
- Never push, never switch the main checkout's branch, and never edit `ROADMAP.md`,
  `INBOX.md`, `REVIEW.md`, or `.agent/`.
- Commit progress in the worktree as you go.
- Write `TRACK.md` at the worktree root (3-line summary, what was tried with exact
  commands/numbers, what worked/didn't, limits, and either a proposed milestone in layout
  format or `"nothing worth it"`), commit it, and report back.
