---
name: roadmap
description: Start, convert, or tidy a milestone-flow roadmap when the user describes a project or asks to revise its plan.
---

# Roadmap

Read the [layout reference](../../references/layout.md). Use the live project, its
existing docs and code, `briefs/`, `.agent/decisions.md`, and relevant archive
entries as evidence. Preserve existing content when converting an older roadmap;
archive the original first. Do not invent requirements or erase decisions.

If the target or a crucial constraint is unclear, ask only what blocks a sensible
plan. For an experiment, obtain the user's expected outcome, metrics in priority
order, and hard limits before choosing among options. Resolve implementation
choices yourself and record consequential ones as milestone rulings.

Create three to seven milestones of focused work when the project warrants them.
Each ends with an observable result. Mark sparse review gates according to the
layout; write `After:` dependencies for work whose result builds on an earlier
one. Put later ideas in the Inbox.

Write `ROADMAP.md`, `INBOX.md`, `.agent/README.md`,
`.agent/milestones/.gitkeep`, milestone files with `Status: planned`, and
`.agent/decisions.md`. Add a short `AGENTS.md` map without replacing existing
project rules. If the project already uses this layout, update only what changed,
archive old completed milestone files, and keep the roadmap short.

Check that every Next item has a milestone file, every dependency names an existing
milestone, and pending reviews are reflected under Waiting on you. Commit the plan
in a Git repo if appropriate. Reply with the next observable result and any ruling
the user is likely to want to change.
