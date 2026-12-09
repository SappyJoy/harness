---
name: layout
description: File layout and workflow contract for a milestone-flow project (ROADMAP.md, INBOX.md, REVIEW.md, notes/, .agent/, AGENTS.md maps, stacked gates, After:/Wait-for:, milestone sizing, and checkpoint + squash-merge commits). Load before creating or changing any workflow file.
---

# Project layout

Read [the layout reference](../../references/layout.md) before creating or changing any
milestone-flow file unless it is already in this conversation.

Key invariants enforced across skills and hooks:

- **Two audiences:** human docs (`ROADMAP.md`, `INBOX.md`, `REVIEW.md`, `briefs/`,
  opt-in `notes/`) stay short, plain, and free of agent-process detail; agent state lives
  in `.agent/` (`milestones/`, `decisions.md`, `review/`, `think/`, `archive/`).
- **Orchestrator doc allowlist:** in a milestone-flow repo (`ROADMAP.md` +
  `.agent/milestones/`), the main orchestrator session directly edits only workflow/map
  files (`ROADMAP.md`, `INBOX.md`, `REVIEW.md`, `.no-brief`, `.agent/`, `briefs/`,
  `notes/`, and `AGENTS.md`/`CLAUDE.md` maps). All code, test, config, and product edits
  belong to a delegated `milestone-runner` subagent (`orchestrator_guard.py` enforces this
  on `apply_patch`).
- **Stacked gates & dependencies:** at a `🚦` gate, stack the review into `REVIEW.md`,
  squash-merge the milestone into `main`, and immediately continue `Next` (including
  `After:` merge-order dependents). Only `Wait-for:` review-approval dependents (or open
  `(you)` blockers) pause.
- **Sizing & commits:** pack vertical deliverables (implementation + tests + verification)
  into substantial milestones; commit at meaningful checkpoints on `feat/<slug>` (no
  ceremony commits) and squash-merge into `main` as one clean commit per milestone after
  passing `suites.py`.
- **Maps:** root and role-folder `AGENTS.md` files document structure, commands, and
  traps without duplicating roadmap or decision history; Milestone Finish keeps them
  current. Preserve any existing project rules.
