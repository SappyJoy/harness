---
name: tour
description: A guided tour of about 20 minutes through one part of a project, on demand. Claude leads six to ten stops; each opens a file and line in the user's nvim, says why it matters, names what to try with `gd` and `grr`, and asks a question, so the user really knows that part, for instance before explaining it to colleagues. Use for `/milestone-flow:tour [part]`, or when the user asks to be walked through a part of a project.
argument-hint: "[part]"
---

# Tour

Claude drives the project and the user steers and judges results. When they must really
know a part, a tour gets them there: a conversation of about 20 minutes, typed, not a
lecture. The user follows in nvim with LSP (`gd` goes to a definition, `grr` lists the
uses) and answers one question per stop, so what they think they know gets checked. It
runs when the user asks, on any project, with or without notes.

Arguments: $ARGUMENTS

A tour reads the project and changes no code. It touches only the topic note it found
stale and the Inbox.

## 1. Pick the part

- The user named one: that one.
- Otherwise the part that changed most in the last 30 days. The candidates are the topic
  notes (the map in `notes/index.md`, with the paths each gives under "where it
  lives"), or without notes the top-level folders. Count the lines changed in each
  one's files with `git log --since="30 days ago" --numstat --format=`.
- Nothing changed in that time: offer three parts and let the user choose.

Say your choice in one line with the reason ("the board: 412 lines changed since 16
Sep, the most") and that they can name another part. Then plan, without waiting.

## 2. Plan the stops

Read the part's topic note and the code behind it, then choose six to ten stops that
follow how the part works, in the order things happen (an entry, the core, the edges),
not the order of the files. The first stop shows where the part sits; the last, how it
connects to the rest. For each stop settle:

- **The place**: the file and line. Read the file now, so the line is right.
- **The symbol** the cursor should land on, from that line.
- **Why it matters**: one or two sentences in the user's terms (what the code is for
  here), not a paraphrase of it.
- **What to try**: `gd` on a symbol and where it leads, `grr` on another and what the
  user will find. `grr` lists the definition and every use except the one on the line
  the cursor is on, and jumps straight there when only one is left; so name the
  entries the user will see ("the definition and two other uses, at lines 208 and
  498"), not the count `findReferences` gives. With the `LSP` tool loaded, check each
  with `goToDefinition` and `findReferences` and name what really comes back; never
  send the user to a `gd` that lands nowhere. Without the tool, only name what you
  have seen by reading.
- **A question** that checks the picture the user is forming, about why or what
  happens if, answerable from what they just looked at ("what do you expect when the
  file is missing?"). Not trivia, not yes or no. Know your own answer.

## 3. Lead

The first message: the part and why, "N stops, about 20 minutes", the stops' titles in
one line each, and how it goes (`next`, `back`, `skip`, `where`, `stop`, or any
question). Then stop 1 in the same message.

One stop per message, ten lines at most, in this shape:

```
Stop 3 of 8 · <title>   path/to/file.py:42
<why it matters>
Try: `gd` on `name` → <where it lands>. `grr` on `other` → <what you will see>.
Question: <the question>
```

Open the stop in the user's nvim first, with the path of the file in the project as it
is on disk (the base directory is the folder this file is in):

```sh
python3 <base directory>/open_stop.py <file> <line> <symbol>
```

- `opened`: say nothing about it.
- `opened, but …`: your line or symbol was wrong. Read the file again and fix the stop
  before you send it.
- A line starting with `:e +`: no nvim could be told. Show the line in a code block
  under the stop for the user to type, and once, in the first stop, add the reason in
  the script's second line and that a Claude started from nvim (`<leader>at`) opens the
  stops itself.

Then wait. When the user answers, say in one to three sentences whether that is right;
if it isn't, correct the picture and point to the line that shows it. If their message
also says `next`, go straight on to the next stop; otherwise wait for `next`. A question
of theirs gets a short answer from the code (a file and line), then back to the tour.
`back` opens the previous stop again, `skip` drops the question, `where` lists the stops
with the current one marked, `stop` ends the tour early.

## 4. Close

After the last stop, or at `stop`:

1. Sum up in three lines: what the part does, the one thing to remember, and what the
   answers showed was fuzzy (worth another look next time).
2. **The note**: if a stop showed the part's topic note stale (a path, a diagram, a
   behaviour that no longer holds), rewrite it with the `milestone-flow:notes` skill
   so it reads true today, check it, and commit `docs(notes): <topic> after the tour`.
   Say what you fixed. Without notes, skip this.
3. Anything the user said should change, or that looked wrong to either of you, goes to
   the Inbox as a note each (the `milestone-flow:inbox` skill), in a project that has an
   INBOX.md; elsewhere say it in the summary. Don't change code.

Commit only the note, on the current branch, even when the tree holds other changes:
they aren't yours. `git add <path>` and then `git commit <path>` with the same path, so
that what someone else staged stays out of your commit.

If the branch isn't main, or a milestone is running, say once that the tour shows the
code as it is on this branch.
