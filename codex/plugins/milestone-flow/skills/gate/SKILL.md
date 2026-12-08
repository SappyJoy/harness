---
name: gate
description: Write or resolve a result review at a milestone-flow gate when a visible milestone result needs judgment or the user answers REVIEW.md.
---

# Gate

Read the [layout reference](../../references/layout.md), the milestone's
`Result`, `Checks`, and `Log`, plus its implementation. A review is for the
result the user can judge, not for an internal design choice.

## Write

Verify each Result claim against the planned check. Record exact commands and
outcomes, and state what each test does and does not guarantee in plain language.
After tests pass, run a focused independent code review of changes since the
previous gate when the Codex review capability is available. Resolve findings
before handing the result back, and record any remaining concern.
For a CLI or TUI, include a short reproducible demo or recording when practical;
the bundled [demo recorder](demo.sh) can record a script with `asciinema` and
convert the recording with `agg`. For a UI, capture the actual result. Put large
evidence in `.agent/review/` and link it. Include unresolved limitations and the
rulings since the last gate.

Write or append to `REVIEW.md`: what changed, how to try it, the checks, the
limitations, any question that needs judgment, and what an answer changes. When
several reviews wait, open with a table of each review and its dependent work.
Mark the milestone `review`, update Waiting on you, and commit if appropriate.
Continue only milestones independent of its result. Do not represent an unrun
check as passing.

## Resolve

If the user accepts (`M<n> ok`, or `go` for every pending review), archive the
review, remove its Waiting line, mark the milestone done, and unblock dependent
work. Record any lasting user decision in `.agent/decisions.md`. If the milestone
is on its own branch, land it locally using the milestone skill's Git guidance.

If the user requests changes, turn them into a focused fix milestone before
dependent work. Keep the old review as history. For an unmerged branch, revise
the milestone there if possible. If the user says `later`, leave the review and
continue independent work. Ask only when the user's judgment is truly needed;
make the requested result reviewable first.
