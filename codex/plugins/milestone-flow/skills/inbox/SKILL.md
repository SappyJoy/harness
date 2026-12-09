---
name: inbox
description: Add notes to a milestone-flow project's INBOX.md or sort existing notes into ROADMAP.md, milestone files, and .agent/decisions.md. Use when the user says "inbox: …", "add to the inbox", "note for later", edits INBOX.md, or asks to process the Inbox or review comments.
---

# Inbox

First load the [layout reference](../../references/layout.md) (via the `layout` skill),
unless it is already in this conversation.

With note text (e.g. `"inbox: …"`): **Add**. Without: **Sort**.

## Add

1. Split the text into separate top-level bullets, one per idea. Keep the user's words
   verbatim (fix only obvious typos). Add sub-bullets only for details the user gave. Do
   not add attribution to user-dictated notes.
2. Append to `INBOX.md` (creating it from the template below if missing) without altering
   existing notes.
3. Do not act on the notes unless asked.
4. Commit as `docs(inbox): …` (unless a `milestone-runner` is actively working in the
   same checkout — then leave uncommitted for it to sort), and reply with one line per
   note added.

## Sort

Act on what changes planned work; leave future ideas alone. For each note:

- **Feedback, decision, answer to a question, or change to active/planned work:** update
  the milestone file (`Result`, `Plan`) or `ROADMAP.md`, record lasting user decisions in
  `.agent/decisions.md` (edited in place), then remove the note.
- **Clear request for new work in this project:** add a properly sized milestone to `Next`
  with its `.agent/milestones/` file, check gate spacing over all of `Next`, then remove
  the note.
- **Idea, "maybe", question for later, or anything unclear:** leave it untouched.

Never rewrite, merge, or delete a note you have not acted on. Preserve any concurrent
user edits shown by `git diff`. Commit as `docs(inbox): …` (or fold into the active
milestone branch commit during Finish), then reply with:

- **Acted on:** one line per note and what changed.
- **Left:** count remaining; flag any that look done or stale without deleting them.

## `INBOX.md`

```markdown
# Inbox

Notes for later, from you or from the agent. Edit, delete or reorder them freely.
The agent reads new notes when a milestone ends. Start a note with `!` to have it read
sooner.

- <note>
  - <detail>
- <note> (Codex, 2026-12-09)
```

- One top-level bullet per note; sub-bullets for detail.
- User notes have no attribution. Agent-originated ideas end with `(Codex, YYYY-MM-DD)`
  (legacy `(Agent, YYYY-MM-DD)` and `(Claude, YYYY-MM-DD)` are also recognized).
- **Cap of ten agent notes:** keep at most ten untouched agent notes in live `INBOX.md`.
  After adding an agent note, run `python3 <plugin_root>/scripts/inbox_cap.py`
  ([inbox_cap.py](../../scripts/inbox_cap.py)) from the project root and commit its
  changes with the note. It moves only the oldest untouched agent notes past ten, word
  for word, to `.agent/archive/inbox-parked.md`. User notes and agent notes the user
  added a sub-bullet to never move. Name any moved notes in your reply.
- Uncommitted edits to `INBOX.md` are user steering, never stray changes, and never block
  work.
- A leading `!` marks an urgent note: handle it after the current step, not at milestone
  Finish.
- Remove a note only after acting on it, and list it under "Inbox notes I acted on" in
  your next review or reply.

External edits to `INBOX.md` are watched by the `inbox_watch.py` hook on `SessionStart`
and `UserPromptSubmit` (zero `PostToolUse` overhead).
