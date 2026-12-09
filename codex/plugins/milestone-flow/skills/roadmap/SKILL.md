---
name: roadmap
description: Start, convert, or tidy a milestone-flow roadmap (short ROADMAP.md, INBOX.md, .agent/ milestones and decisions, AGENTS.md maps) using vertical milestone sizing, sparse gates, and After:/Wait-for: dependencies. Use when the user describes a new project/problem and wants a plan, or asks to tidy, archive, or convert ROADMAP.md.
---

# Roadmap

First load the [layout reference](../../references/layout.md) (via the `layout` skill),
unless it is already in this conversation. It defines every file, sizing rule, and
dependency rule below.

Pick the mode:

- **Start**: there is no `ROADMAP.md`.
- **Convert**: `ROADMAP.md` exists but does not follow the contract (long phases, an
  Inbox or Decisions section inside it, no `.agent/milestones/`).
- **Tidy**: the project already follows the contract.

## Start

1. Understand the problem from the prompt, conversation, code, and docs. Search
   `.agent/archive/` and `.agent/decisions.md` in the working tree for key words and
   quote what earlier milestones learned (dead ends, numbers) in the Goal of relevant
   milestones. If the target, metric, or data is unclear and no `briefs/` file covers it,
   ask first in one line whether to think it through with the [think skill](../think/SKILL.md);
   otherwise ask at most three blocking questions in one message (for an experiment, ask
   for the target: expected outcome, metrics in priority order, hard limits). Resolve
   implementation details yourself and log them as `(ruling)` entries in the milestone Log.
2. Cut the work into substantial, self-contained vertical deliverables following the
   contract's **Milestone sizing** rules (AA-Coding-Agent-Index scale: implementation,
   tests, and real verification in one pass, never standalone config/types/plumbing/tests
   milestones). Prefer fewer, meatier milestones (typically 2–5 in `Next`), each ending
   in an observable result. Park further ideas in `INBOX.md`.
3. Mark sparse `🚦` gates per the contract (first visible result is usually a gate; avoid
   two gates in a row; make the third a gate if three in a row have none). Set
   `After: M<k>` whenever a milestone builds on `M<k>`'s merged code or artifacts
   (merge-order only: starts immediately once `M<k>` merges to `main`, even while its
   review waits in `REVIEW.md`). Reserve `Wait-for: M<k>` strictly for rare high-rework
   forks that must wait for review acceptance.
4. Write `ROADMAP.md`, `INBOX.md` (using the [inbox skill](../inbox/SKILL.md) template),
   `.agent/README.md`, `.agent/milestones/.gitkeep`, `.agent/milestones/M<n>-<slug>.md`
   (`Status: planned`), `.agent/decisions.md` (user decisions by topic + `## Target` if
   applicable), and seed `AGENTS.md` maps (Maps below) once code exists.
5. Commit as `docs(roadmap): …`. Reply with the `Next` section and the one or two rulings
   the user is most likely to overturn.

## Convert

Move content; never drop it. Read every line of the existing roadmap before writing.

1. `git mv` the old roadmap to `.agent/archive/roadmap-before-conversion.md` (commit the
   move alone first so `git log --follow` keeps history).
2. Map its contents to the layout contract: description + 1–3 sentence `Now`; open phases
   to `Next` + milestone files (keeping old numbers when unique, folding adjacent tiny
   setup/plumbing phases into the vertical deliverable they serve); existing phase detail
   files `git mv`'d with the contract header prepended; blockers to `Waiting on you`; last
   three finished items to `Done recently`; inbox items verbatim to `INBOX.md`; decisions
   to `.agent/decisions.md`.
3. Verify line by line that every open item and note landed in a new file; name anything
   unplaced.
4. Identify contradicting process rules in `AGENTS.md` / `README.md`, show replacements
   pointing to milestone-flow, and update them only after user OK (keep a Waiting line
   until answered).
5. Commit and reply with `Now`, `Next`, any process rules awaiting OK, and `INBOX.md` size.

## Tidy

1. Archive any finished milestones still in `Next` or `.agent/milestones/` (`Status: done`,
   `Done recently` keeps 3, `git mv` to `.agent/archive/`).
2. Sync `Now` and `Waiting on you` from `git log`, milestone files, and `REVIEW.md`.
3. Move anything disallowed or past 40 lines out of `ROADMAP.md`. Confirm 1:1 match
   between `Next` and `.agent/milestones/`.
4. Re-check vertical milestone sizing (fold tiny unstarted micro-milestones into the
   feature they serve), gate spacing, `After:` merge-order lines, and `Wait-for:` (keep
   rare).
5. Seed `AGENTS.md` maps (Maps below) if root `AGENTS.md` has no `## Map`. Convert an old
   append-only `.agent/decisions.md` (Decisions below) if needed.
6. Commit as `docs(roadmap): …` and reply in 2–3 lines with what changed.

## Maps

When root `AGENTS.md` (or legacy `CLAUDE.md`) has no `## Map`:

1. Inspect the project's docs and top-level directories to identify folders with a clear
   role of their own.
2. Add `## Map` to root `AGENTS.md` (preserving existing rules) with parts, build/test/run
   commands, and traps.
3. Write a concise (~30 lines) `AGENTS.md` in each role folder with its job, public entry
   points, test command, import boundaries, and traps. Copy facts from code; invent none.
4. Commit as `docs(map): seed the AGENTS.md maps`.

## Decisions

To convert an old append-only `.agent/decisions.md` into decisions in force:

1. `git mv .agent/decisions.md .agent/archive/decisions-before-conversion.md` and commit
   that move alone.
2. Keep every binding user decision grouped by topic with dates; move durable workflow/code
   conventions from rulings to the relevant `AGENTS.md`; list every dropped user decision
   with what replaced it and verify nothing was lost silently.
3. Commit as `docs(roadmap): convert decisions.md to decisions in force`.
