# Milestone-flow layout

A project uses this workflow when `ROADMAP.md` and `.agent/milestones/` exist.
`notes/` is optional. Keep project source documentation separate from workflow files.

## `ROADMAP.md`

Keep it to roughly one screen (40 lines). Sections, in order:

```markdown
# Project name

One to three sentences on what the project is and why.

## Now

One to three sentences on current work and what waits on whom.

## Waiting on you

- [ ] Review M2 — in REVIEW.md; M4 waits for it

## Next

- [ ] M3 🚦 Title — observable result
- [ ] M4 Title — observable result

## Done recently

- [x] M2 Title (YYYY-MM-DD) — observable result
```

Omit `Waiting on you` when empty. Keep the last three completed milestones under
`Done recently`; move older milestone files to `.agent/archive/`. IDs are assigned
in order and never reused. Each `Next` line has a matching milestone file.

## Milestones

Store one file for each open milestone at `.agent/milestones/M<n>-<slug>.md`:

```markdown
# M3 🚦 Title

Status: planned
Branch: feat/slug
After: M2

## Goal

Why this work matters.

## Result

What the user can see or do when it is done.

## Checks

For a gate, name a concrete check for each Result claim before implementation.

## Gate

Yes or no, and why.

## Plan

- [ ] Bounded step

## Log

- YYYY-MM-DD: progress or a ruling, with its reason and cost if wrong.
```

`Status` is `planned`, `active`, `review`, or `done`. `After:` is optional; name
milestones whose result this work builds on. A pending review blocks only milestones
that depend on its result. A result is dependent when it uses, changes, or extends
the reviewed UI, command, format, or behavior; sharing a file alone is insufficient.

Mark a gate with 🚦 when the user can judge a visible result and their judgment
could change later work. Use about one gate per two to four milestones. An internal
data model, routine refactor, or bug fix with a clear expected result is usually not
a gate. Publishing, deletion, and other irreversible actions require their own
authorization; a gate is for reviewing a result, not authorizing such an action.

Record a choice Codex made as a `(ruling)` Log line: what, why, and cost if wrong.
Put only the user's decisions in `.agent/decisions.md`, grouped by topic, updated
in place. For experiments, record the user's expected outcome, metrics in priority
order, and hard limits there. Keep measured results and a reversible runner-up in
the milestone Log.

## Shared files

`INBOX.md` contains notes the user and Codex can edit. Never discard an unhandled
note. Prefix `!` for a note that should be read after the current step. Codex's own
notes are marked `(Codex, YYYY-MM-DD)` and capped at ten, archiving older untouched
ones under `.agent/archive/`.

`REVIEW.md` exists only while a gate awaits the user. Start with a table if several
reviews wait, including what each one blocks. For each review, state the result,
how to try it, checks actually run and what each guarantees, limitations, rulings,
and any questions. Link demos and screenshots from `.agent/review/` when useful.
On acceptance, move the review into `.agent/archive/` and remove its Waiting line.

`briefs/` holds one-screen research briefs. `notes/` contains small linked Markdown
notes about the present project, with `notes/index.md` as its entry point and
`notes/journal/` for milestone history. Notes are opt-in.

`AGENTS.md` maps the repo: where to change a feature, commands to check it, and
rules that bite. Add a nested `AGENTS.md` only for a folder with its own stable
role. Avoid repeating the roadmap or decision history there.

Commit workflow changes on the current branch in a Git project, unless the user
asked to leave them uncommitted. Do not push without authorization.
