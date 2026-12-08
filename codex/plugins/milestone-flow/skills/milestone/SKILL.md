---
name: milestone
description: Carry out the next unblocked milestone in a milestone-flow project when the user says "go" or asks to continue the roadmap.
---

# Milestone

Read the [layout reference](../../references/layout.md), `ROADMAP.md`,
`INBOX.md`, `.agent/decisions.md`, any pending `REVIEW.md`, the selected
milestone file, and only the code/docs relevant to its Result. Check Git status
and preserve user changes. Search the archive for closely related past work and
numbers before repeating an experiment.

If you are `milestone-runner`, work only on the assigned milestone in its
designated checkout. Follow **Build and verify**, then hand back to the parent.

In a project with no source yet, write a short brief under `briefs/` before
the first source file. The local Codex hook enforces this for `apply_patch`
when enabled. If the user explicitly wants a throwaway project, record that
with `.no-brief` and proceed.

Choose the first planned milestone not blocked by a review or unmet `After:`
dependency. If none is ready, explain the specific review or other input needed.
Set it active and update Now. In a Git repo, use a focused branch or worktree when
it helps isolation. Do not switch a checkout with user changes or work around
worktree isolation. Keep enough state in project files that a fresh session can
continue.

## Delegate the milestone

The parent assigns each milestone to `milestone-runner` by default, including
small milestones. Give the runner one milestone, its designated branch or
checkout, and the relevant user instructions. The parent owns evaluator
dispatch, review, and landing.

| Milestone work | Runner model | Reasoning effort |
|---|---|---|
| Docs, skill text, plumbing, or an established pattern | `gpt-6.2-sol` | `medium` |
| A small implementation or a bug with a known cause | `gpt-6.2-sol` | `high` |
| A new design, work across many modules, a bug with an unknown cause, review rework, or a failed-runner restart | `gpt-6.2-astra` | `high` |

Use the higher tier if several rows fit. Apply the user's model and effort
overrides for the run, keeping the table pick for any setting they leave open.
Pass the pick to the spawn tool, announce it with the reason, and log it in the
milestone. When the spawn tool requires a fresh context for overrides, include
the milestone path, project and checkout, user constraints, and handback
requirements in the spawn message. If delegation is unavailable, say so and
continue directly when authorized.

At a gate, ask `milestone-evaluator` to plan a concrete check for each
`## Result` claim before the runner implements, then independently run the
checks after the build. Use `gpt-6.2-sol` at `medium` for evaluation by default.
Record the planned checks under `## Checks` and require the actual command and
observed output for each verdict. If an evaluator cannot run, record that in
the review and verify what you can directly.

## Build and verify

Work through the assigned Plan and verify each result with real commands or
visible output. Mark checks as run only when they actually ran. Run focused
checks while building and the project's full relevant suite once before
completion. Inspect the visible result before claiming completion. Keep logs
concise, including measurements, blocked steps, and consequential rulings. The
runner hands back after this step, with any steering it handled and any remaining
blockers.

## Review and land

As new steering arrives in the Inbox or chat, integrate it at the next safe
step. Record lasting user decisions in `.agent/decisions.md`. If an action needs
user authorization, do all preparatory work first and put the exact pending
action under Waiting on you; continue independent work.

Before finishing, update any opted-in `notes/`, `AGENTS.md` maps affected by the
change, and the roadmap. At a gate, run the gate skill to write `REVIEW.md` with
evidence; mark the milestone `review` and continue with the next independent
milestone if the user asked for an ongoing run. For a non-gate, mark it done,
archive its file, and move its result to Done recently. Commit local changes in
a Git repo. Fast-forward the main branch when possible without disturbing local
changes. Keep the milestone branch and report any conflict or non-fast-forward.
Never push or publish without authorization.
