---
name: inbox
description: Add notes to the project's INBOX.md, or sort the notes in it. Use when the user says "inbox: …", "add to the inbox", "note for later" or "write this down", or asks to sort, file or process the Inbox or their review comments.
argument-hint: "[note text]"
---

# Inbox

First load the layout contract with the `milestone-flow:layout` skill, unless it's
already in this conversation. Its decisions.md section applies here; the rules for
INBOX.md itself are in the section **INBOX.md** below.

Arguments: $ARGUMENTS

With note text (in the arguments, or "inbox: …" in the user's message): **Add**.
Without: **Sort**.

## Add

1. Split the text into separate notes, one per idea. Keep the user's words; fix only
   obvious typos. Add sub-bullets only for details the user gave. No attribution:
   dictated notes are the user's.
2. Append the notes to INBOX.md, creating it from the template below if it's
   missing. Don't touch the existing notes.
3. Don't act on the notes unless the user asked you to.
4. Commit as `docs(inbox): …`, and reply with one line per note added.

## Sort

Act on what changes planned work; leave ideas alone. For each note:

- **Feedback, a decision, an answer to one of your questions, or a change to current
  or planned work**: update the milestone file (Result, Plan) or ROADMAP.md, add a
  decision to `.agent/decisions.md` (edit in place, as the layout says), then remove
  the note.
- **A clear request for new work in this project** ("add X", "do Y"): add a
  milestone to Next with its file, mark a gate by the contract's rules, then remove
  the note.
- **An idea, a "maybe", a question for later, or anything unclear**: leave it.

When you added milestones, check the gate rules over all of Next, as the contract
says.

Never rewrite, merge or delete a note you haven't acted on.

Commit as `docs(inbox): …`, then reply with:

- **Acted on:** one line per note: the note, then what changed.
- **Left:** how many notes remain. Name any that look done or stale, but don't
  delete them.

## INBOX.md

```markdown
# Inbox

Notes for later, from you or from the agent. Edit, delete or reorder them freely.
The agent reads new notes when a milestone ends. Start a note with `!` to have it read
sooner.

- <note>
  - <detail>
- <note> (Agent, 2026-10-07)
```

- One top-level bullet per note; sub-bullets for detail.
- A note the user dictates ("inbox: …") is theirs: keep their wording, add no
  attribution. When they add detail to one of their notes, it goes in as sub-bullets
  of that note. A note the agent adds on its own (an idea, a suggestion, a question that
  can wait) ends with `(Agent, <date>)` (legacy `(Claude, <date>)` is also recognized).
- **At most ten of the agent's own notes** (those ending `(Agent, <date>)` or legacy `(Claude, <date>)`) stay in INBOX.md,
  wherever the agent adds one (this skill, a milestone's Finish, a gate). After adding a
  note, run `python3 <plugin_root>/scripts/inbox_cap.py` (two directories above this
  `SKILL.md`, i.e. [inbox_cap.py](../../scripts/inbox_cap.py)) in the project root,
  and commit its changes with the note. It moves the oldest ones past ten, word for word,
  to `.agent/archive/inbox-parked.md`, which the archive search finds. The user's own
  notes, and an agent note the user added a line to, never move. Name what moved in the reply.
- Uncommitted edits to INBOX.md are the user's notes, not stray changes. They never
  block work: the agent commits them with its next `docs(inbox): …` commit.
- A note starting with `!` is urgent: the agent handles it after its current step, not
  at the end of the milestone.
- The agent removes a note only after acting on it: the plan has changed (milestone
  file) and the decision is in `.agent/decisions.md` (edited in place). The agent then lists the note
  under "Inbox notes I acted on" in its next report (REVIEW.md or chat).
- The agent never deletes, merges or rewrites notes it hasn't acted on. That's the
  user's job.
- Ideas for later stay until the user schedules them, or until the agent proposes a
  milestone for one at a gate.

While the agent works, a hook watches INBOX.md and tells it which lines changed.
