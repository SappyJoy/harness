---
name: track
description: Start a side track, a background Claude in its own worktree that explores one question while the user and the main session go on, then take or drop what it finds. Use for `/milestone-flow:track <what to explore>`, when the user asks for a second agent to try another direction at the same time, and for "take track <slug>" or "drop track <slug>".
argument-hint: "<what to explore>"
---

# Track

A side track is a question the user wants explored in parallel: how could the scorer see
books merged into an armchair, would another library be faster. It is not a milestone: it
has no id, may end in nothing, and never merges by itself. The main session stays in the
user's checkout. The track is a background session (`claude --bg`) in a worktree of its
own, `.claude/worktrees/track-<slug>`, on the branch `worktree-track-<slug>`, started from
the checkout's current HEAD, so it sees the code the user works on.

Load the `milestone-flow:layout` skill first, unless it is already in this conversation.

Arguments: $ARGUMENTS

## Start

1. Settle three things, asking only for what you cannot read from the project:
   - the **question**, in the user's words, plus what they said about where to look;
   - a short **slug** for it (`scorer-books`);
   - the project's **data not in git** the track must read (apartment: `data/catalog/`):
     the track reads it from this checkout and never writes there. Anything it needs on
     the GPU is off unless the user said the card is free (`--gpu-free`).
2. Run, from the project's main checkout:

   ```
   python3 ${CLAUDE_SKILL_DIR}/start_track.py --slug <slug> --idea "<question>" \
     [--data data/catalog/ ...] [--gpu-free]
   ```

   `--dry-run` prints the prompt it would give. The script sets `worktree.baseRef: "head"`
   in `.claude/settings.local.json` (merged into the file; say so in your reply, it is the
   user's local file), hides `.claude/worktrees/` from `git status`, and starts the
   session with `permissions.denyInsteadOfPrompting` (a call that would wait for an answer
   is denied and the track goes on, naming it in `TRACK.md`) and `--permission-mode auto`,
   whatever the project's default mode. The worktree appears when the session first writes a file.
3. Reply in two lines: the track's name and that it reports in `TRACK.md`; the control
   board lists it as a session while it works and under Needs you once it has a report.
   `claude attach track-<slug>` talks to it. Then go on with what you were doing.

## Take

"take track <slug>": read `.claude/worktrees/track-<slug>/TRACK.md` and tell the user the
summary. Then, in the main checkout:

1. Copy `TRACK.md` to `.agent/archive/tracks/<slug>.md`.
2. Remove the worktree but keep the branch: `git worktree remove
   .claude/worktrees/track-<slug>` (it refuses if the worktree has uncommitted files:
   look at them first). Then take the session off the list: its id is in
   `claude agents --json --all --cwd .` (`claude rm <id>`).
3. `git branch -m worktree-track-<slug> feat/<slug>`: the track's commits are the starting
   point of the milestone. On that branch, `git rm TRACK.md` and commit, so the report
   (kept in the archive) does not reach main with the milestone.
4. Add the proposed milestone to Next in ROADMAP.md and make its file in
   `.agent/milestones/` from the proposal, with `Branch: feat/<slug>` and a Log line
   saying it starts from the track. Give it the next free id, and a gate when it changes
   what the user sees or uses. A `(you)` step in the report (a call the track was denied,
   because nobody could answer its prompt) goes under Waiting on you in ROADMAP.md, with its
   command. Commit as `docs(roadmap): …`.

## Drop

"drop track <slug>": copy `TRACK.md` as in Take, then `claude rm <id>`. It refuses while the
worktree holds commits that exist on no remote, and prints the exact `--discard-unpushed
<commit>@<worktree-id>` to run again; that removes the worktree and its commits, so run it
only for a drop. Then `git branch -D worktree-track-<slug>` if the branch is still there.
`TRACK.md` stays in `.agent/archive/tracks/`; a `(you)` step in it goes under Waiting on you
as in Take; commit it as `docs(roadmap): …`. A track
with no `TRACK.md` (stopped early): say so, and drop it only if the user insists.

## Rules for the track's session

They travel in its start prompt (`start_track.py`), not in an agent type: read untracked
data from the main checkout and never write there; write only in the worktree; no GPU
unless told; never push; never edit ROADMAP.md, INBOX.md, REVIEW.md or `.agent/`; report
in `TRACK.md`, then push `<project>: track <slug> is done — TRACK.md` to the desktop and phone (the
status monitors can also identify the track by its slug).

## Where a track lives

A side track is an open question explored in parallel by a background session in a
worktree of its own (the `milestone-flow:track` skill). It is not a milestone and has no
id. Its worktree is `.claude/worktrees/track-<slug>` on the branch
`worktree-track-<slug>`, started from the main checkout's HEAD. It reports in `TRACK.md`
at the worktree's root (a summary, what was tried with numbers, a proposed milestone or
"nothing worth it") and never edits ROADMAP.md, INBOX.md, REVIEW.md or `.agent/`. The user
takes it (the proposal becomes a milestone on the branch `feat/<slug>`) or drops it; either
way the report is kept in `.agent/archive/tracks/<slug>.md` and the worktree goes.
