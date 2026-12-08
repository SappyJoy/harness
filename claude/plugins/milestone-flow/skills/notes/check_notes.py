#!/usr/bin/env python3
"""Check a project's notes/ against the notes skill's rules.

Usage: check_notes.py [NOTES_DIR]   (default: notes)
Prints one problem per line and exits 1, or prints how many notes there are and
exits 0. Problems: no index.md, a wikilink that leads nowhere or to a heading the note
doesn't have, a wikilink in a table with a bare `|`, a note no other note links to or
the index can't reach, a note that links to no other, a first line that isn't
`# <file name>`, frontmatter, more than 60 lines, two notes with the same name,
an embed whose name two files have, and a Markdown image with a path.
Links resolve as Quartz resolves them: by the exact name, or by the path from NOTES_DIR;
a link that isn't a note's may be a doc's, by its path from the repo (NOTES_DIR's parent),
which `notes` serves next to the notes.
"""

import re
import sys
from pathlib import Path

MAX_LINES = 60
# [[name]], [[name#heading]], [[name|text]], and [[name\|text]] in a table
WIKILINK = re.compile(r"\[\[([^\]|#\\]*)(?:#([^\]|\\]*))?(?:\\?\|[^\]]*)?\]\]")
# a table row's [[name|text]] whose pipe isn't escaped: Markdown splits the cell there
TABLE_PIPE = re.compile(r"\[\[([^\]]*?(?<!\\)\|[^\]]*)\]\]")
# an ATX heading: up to 3 spaces, 1-6 #, its text, optional closing #s
HEADING = re.compile(r"^ {0,3}#{1,6}[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)")
# inline code, where [[…]] isn't a link; a wikilink is matched first, so code in it stays
LINK_OR_CODE = re.compile(r"(\[\[[^\]]*\]\])|`[^`]*`")
# ![alt](path), not ![alt](https://…): Quartz resolves a path with a folder from the root
MARKDOWN_IMAGE = re.compile(r"!\[[^\]]*\]\((?![a-z][a-z0-9+.-]*:)([^)\s]+)[^)]*\)")
# what `notes` doesn't serve: the notes themselves, Claude's files and its instructions
NOT_DOCS = (".agent/", "notes/")
NOT_DOC_NAMES = {"CLAUDE.md", "CLAUDE.local.md", "AGENTS.md"}


def is_doc(repo: Path, target: str) -> bool:
    """A file of the repo that `notes` serves at this path, as written or with .md."""
    if target.startswith(NOT_DOCS) or ".." in target.split("/"):
        return False
    for path in (repo / target, repo / f"{target}.md"):
        if path.is_file() and path.name not in NOT_DOC_NAMES:
            return True
    return False


def outside_fences(text: str) -> list[str]:
    """The lines of text that aren't in a fenced code block."""
    kept, fence = [], ""
    for line in text.splitlines():
        match = FENCE.match(line)
        mark, rest = match.groups() if match else ("", "")
        if mark and not fence and not (mark[0] == "`" and "`" in rest):  # not ```code```
            fence = mark
        elif mark and fence and mark[0] == fence[0] and len(mark) >= len(fence) and not rest.strip():
            fence = ""  # closed by the same character, at least as many, and nothing else
        elif not fence:
            kept.append(line)
    return kept


def prose(text: str) -> str:
    """The text without fenced code blocks and inline code, where [[…]] isn't a link."""
    return "\n".join(LINK_OR_CODE.sub(lambda m: m.group(1) or "", line)
                     for line in outside_fences(text))


def slug(heading: str) -> str:
    """A heading's anchor, as Quartz makes it (github-slugger): lower case, punctuation
    dropped, spaces as hyphens. A link's anchor isn't trimmed: Quartz doesn't either."""
    return re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-")


def split_frontmatter(text: str) -> tuple[bool, str]:
    if text.startswith("---\n"):
        end = text.find("\n---", 4)
        if end != -1:
            return True, text[end + 4 :].lstrip("\n")
    return False, text


def visible_files(notes_dir: Path) -> list[Path]:
    """Every file under notes_dir, leaving out hidden ones (.obsidian/, .git)."""
    return [p for p in notes_dir.rglob("*") if p.is_file() and not any(
        part.startswith(".") for part in p.relative_to(notes_dir).parts)]


def problems(notes_dir: Path) -> list[str]:
    files = visible_files(notes_dir)
    notes = sorted(p.relative_to(notes_dir).as_posix() for p in files if p.suffix == ".md")
    file_names = [p.name for p in files]
    file_paths = {p.relative_to(notes_dir).as_posix() for p in files}
    stems = [Path(note).stem for note in notes]
    by_name = {stem: note for stem, note in zip(stems, notes) if stems.count(stem) == 1}
    by_path = {note.removesuffix(".md"): note for note in notes}
    found: list[str] = []
    if "index.md" not in notes:
        found.append("index.md is missing")

    by_stem: dict[str, str] = {}
    for note in notes:
        stem = Path(note).stem
        if stem.lower() in by_stem:
            found.append(f"{note}: another note has the name {stem}")
        else:
            by_stem[stem.lower()] = note

    links_out: dict[str, set[str]] = {note: set() for note in notes}
    headings: dict[str, set[str]] = {}

    def has_heading(note: str, heading: str) -> bool:
        if note not in headings:
            text = split_frontmatter((notes_dir / note).read_text(encoding="utf-8"))[1]
            matches = (HEADING.match(line) for line in outside_fences(text))
            headings[note] = {slug(m.group(1)) for m in matches if m}
        return slug(heading) in headings[note]

    for note in notes:
        text = (notes_dir / note).read_text(encoding="utf-8")
        has_frontmatter, body = split_frontmatter(text)
        if has_frontmatter:
            found.append(f"{note}: has frontmatter")
        first = body.splitlines()[0] if body.strip() else ""
        title = "# " + Path(note).stem
        if note == "index.md" and not first.startswith("# "):
            found.append(f"{note}: first line should be a '# ' title")
        elif note != "index.md" and first != title:
            found.append(f"{note}: first line should be '{title}'")
        lines = len(text.splitlines())
        if lines > MAX_LINES:
            found.append(f"{note}: {lines} lines, more than {MAX_LINES}")
        text_only = prose(body)
        for match in MARKDOWN_IMAGE.finditer(text_only):
            found.append(f"{note}: ![]({match.group(1)}): embed images as ![[{Path(match.group(1)).name}]]")
        for line in text_only.splitlines():
            if line.lstrip().startswith("|"):
                for match in TABLE_PIPE.finditer(line):
                    found.append(f"{note}: [[{match.group(1)}]] in a table needs \\| for its pipe")
        for match in WIKILINK.finditer(text_only):
            target, heading = match.group(1).strip(), match.group(2)
            key = target.removesuffix(".md")
            # a unique name, else the path from notes/ (a name two notes have: the top one)
            to = note if not target else ("/" not in key and by_name.get(key)) or by_path.get(key)
            if to:
                if to != note:
                    links_out[note].add(to)
                if heading and not has_heading(to, heading):
                    found.append(f"{note}: [[{target}#{heading}]] has no such heading")
            elif "/" not in target and file_names.count(target) > 1:
                found.append(f"{note}: [[{target}]]: two files have that name")
            elif target not in (file_paths if "/" in target else file_names) and not is_doc(
                    notes_dir.resolve().parent, key):
                found.append(f"{note}: [[{target}]] leads nowhere")

    reached, todo = set(), ["index.md"] if "index.md" in links_out else list(notes)
    while todo:
        note = todo.pop()
        if note not in reached:
            reached.add(note)
            todo.extend(links_out[note])
    for note in notes:
        others = links_out[note]
        if note != "index.md" and not any(note in links_out[o] for o in notes):
            found.append(f"{note}: no note links to it")
        elif note not in reached:
            found.append(f"{note}: can't be reached from the index")
        if not others:
            found.append(f"{note}: links to no other note")
    return found


def main(argv: list[str]) -> int:
    notes_dir = Path(argv[1] if len(argv) > 1 else "notes")
    if not notes_dir.is_dir():
        print(f"{notes_dir}: no such folder")
        return 1
    found = problems(notes_dir)
    for line in found:
        print(line)
    if found:
        return 1
    count = sum(1 for p in visible_files(notes_dir) if p.suffix == ".md")
    print(f"{count} notes, no problems")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
