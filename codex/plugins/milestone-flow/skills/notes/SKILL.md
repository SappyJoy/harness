---
name: notes
description: Create or update small linked project notes when the user asks for notes or a milestone changes a project that already has notes/index.md.
---

# Project notes

Notes are opt-in. If `notes/index.md` exists, update the notes affected by a
milestone before closing it. If the user asks to start notes, seed them from
the project's code, docs, roadmap, decisions, and milestone history. If they
ask for one note, update or create that topic and link it from the index.

Use short Markdown files under `notes/`: an index, one note per present part or
concept, `decisions/` for choices users care about, and `journal/` for what
each milestone changed. Keep topic notes about the present; history belongs
in the journal and Git. Link related notes and original project docs. Use a
small diagram, screenshot, chart, or recording when it clarifies the result.
Preserve user edits and do not move project facts out of source docs unless
asked.

Check links and reachability with `python3 <this skill directory>/check_notes.py
notes` from the project root. Commit notes with the work in a Git repo when
appropriate.
