---
name: inbox
description: Add or process notes in a milestone-flow project's INBOX.md when the user says "inbox", edits the Inbox, or steers an active milestone.
---

# Inbox

Read the [layout reference](../../references/layout.md), then read `INBOX.md` and
the active milestone before acting. A note is a short bullet under `## Notes`;
preserve its wording unless the user asks to edit it. Add a user's note verbatim
where possible. Mark Codex's own ideas `(Codex, YYYY-MM-DD)`; keep at most ten
untouched Codex notes in the live Inbox. After adding one, run
`python3 <plugin root>/scripts/inbox_cap.py` from the project root. It moves
only older untouched Codex notes to `.agent/archive/inbox-parked.md`. Never
move a user note or a Codex note the user has edited. Report any notes moved.

If the user supplied new steering during a run, incorporate it at the next safe
step. A leading `!` makes it urgent after the current step. Turn actionable
feedback into milestone Plan changes; record the user's lasting decisions in
`.agent/decisions.md`. Remove a note only after its action is recorded or done.
Later ideas stay in the Inbox until the user schedules them.

If `git diff` shows concurrent user edits, preserve them. In a Git project, commit
processed Inbox changes with the current work unless the user says otherwise.
Report what was handled and what remains.
