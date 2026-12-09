#!/usr/bin/env python3
"""Keep at most N of Codex's own notes in INBOX.md; park the oldest ones in the archive.

A note is Codex's when its top-level bullet ends with `(Codex, YYYY-MM-DD)` (also accepting
`(Agent, YYYY-MM-DD)` and legacy `(Claude, YYYY-MM-DD)`). One the user
has added to (a sub-bullet without that signature) is theirs from then on and never moves.
Parked notes go word for word to .agent/archive/inbox-parked.md under a `## Parked <date>`
heading. Run from the project root after adding a note: inbox_cap.py [--cap N]
"""
import argparse
import datetime
import re
from pathlib import Path

CAP = 10
SIGNED = re.compile(r"\((?:Codex|Agent|Claude), (\d{4}-\d{2}-\d{2})\)\s*$")
ARCHIVE_HEAD = "# Parked Inbox notes\n\nCodex's own notes moved out of INBOX.md by the cap of ten, word for word.\n"


def split_notes(text: str) -> tuple[str, list[list[str]]]:
    """The text before the first note, and the notes as lists of lines."""
    head, notes = [], []
    for line in text.splitlines(keepends=True):
        if line.startswith("- "):
            notes.append([line])
        elif notes:
            notes[-1].append(line)
        else:
            head.append(line)
    return "".join(head), notes


def signatures(note: list[str]) -> list[re.Match | None]:
    """The `(Codex, date)` signature of the note's text and of each of its sub-bullets."""
    parts: list[list[str]] = [[]]
    for line in note:
        if line.startswith("  - "):
            parts.append([])
        parts[-1].append(line.strip())
    return [SIGNED.search(" ".join(p).strip()) for p in parts]


def park(inbox: Path, archive: Path, cap: int = CAP, today: datetime.date | None = None) -> list[str]:
    """Move the oldest of Codex's notes past `cap` to the archive; return their first lines.

    Every signed note counts toward the cap; one with a sub-bullet the user wrote can't move.
    """
    head, notes = split_notes(inbox.read_text())
    sigs = [signatures(n) for n in notes]
    ours = [i for i, s in enumerate(sigs) if s[0]]
    movable = sorted((i for i in ours if all(sigs[i])), key=lambda i: (sigs[i][0].group(1), i))
    moved = movable[:max(0, len(ours) - cap)]
    if not moved:
        return []
    when = (today or datetime.date.today()).isoformat()
    out = archive.read_text() if archive.exists() else ARCHIVE_HEAD
    for i in moved:
        out += f"\n## Parked {when}\n\n" + "".join(notes[i]).rstrip("\n") + "\n"
    archive.parent.mkdir(parents=True, exist_ok=True)
    archive.write_text(out)
    inbox.write_text(head + "".join("".join(n) for i, n in enumerate(notes) if i not in moved))
    return [notes[i][0].rstrip("\n") for i in moved]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--cap", type=int, default=CAP)
    args = ap.parse_args()
    for line in park(Path("INBOX.md"), Path(".agent/archive/inbox-parked.md"), args.cap):
        print("parked:", line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
