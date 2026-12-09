---
name: notes
description: Create, seed, or update small linked Markdown project notes in notes/ (opt-in when notes/index.md exists or the user asks for notes). Use when the user asks for notes ("write a note on…") or a milestone changes a project with notes/index.md.
---

# Project notes

First load the [layout reference](../../references/layout.md) (via the `layout` skill),
unless it is already in this conversation.

Pick the mode:

- **Seed**: `notes/index.md` does not exist and the user asked for notes.
- **Update**: a milestone is finishing in a project that has `notes/index.md`, or a
  change affected what existing notes describe.
- **Write**: the user asks for a note on a topic in a project with notes.

Without `notes/index.md` and without the user asking for notes, write none: notes are
opt-in.

## Seed

1. Read the project's docs (`README.md`, `AGENTS.md`, `docs/`), `ROADMAP.md`,
   `.agent/decisions.md`, `.agent/milestones/`, `.agent/archive/`, and top-level source.
2. Identify the parts the user would name when explaining the project (tools, modules,
   formats, machines, pages) — one topic note each.
3. Write `notes/index.md`, topic notes, `decisions/` notes for binding user decisions and
   user-visible rulings, and `journal/` notes for finished/active milestones. Copy facts
   without deleting source docs unless explicitly asked.
4. Run Check (below), commit `docs(notes): seed the project notes`, and reply with note
   counts and how to view them.

## Update

At milestone Finish, on the milestone branch before squash-merge:

1. Inspect changes since the last journal note (`git log -1 --format=%H -- notes/journal`),
   `.agent/decisions.md` diffs, and the milestone's `Result` and `Log` rulings.
2. Rewrite affected topic notes so they describe the present accurately; add notes for
   new parts, remove deleted parts (updating links; turning journal links to removed notes
   into plain text), and refresh diagrams/screenshots that went stale.
3. Add decision notes for new user decisions and user-visible rulings (rewriting older
   superseded decision notes to link the replacement).
4. Write the milestone journal note (`notes/journal/M<n> <Title>.md` without `🚦`): date,
   user-visible changes, links to the previous journal note, touched topic notes, decision
   notes, and any demo GIF or screenshot.
5. Update `notes/index.md` (map, topic list, last three journal notes).
6. Run Check (below). Leave edits uncommitted on the branch so they fold into the Finish
   commit (outside a milestone, commit as `docs(notes): <what changed>`).

## Write

Create or rewrite the requested topic/decision note, link it from `notes/index.md` and
related notes, run Check (below), commit as `docs(notes): …`, and reply with its title.

## Pictures

Show before telling when a visual clarifies the note:

- **Diagrams & charts:** Mermaid `flowchart TD` (≤12 nodes) or `xychart-beta` blocks.
- **Pages / UIs:** capture a clean screenshot (~1200 px wide, under ~300 KB) under
  `notes/assets/` and embed as `![[name.png]]`.
- **CLI / TUI recordings:** use the gate skill's [demo recorder](../gate/demo.sh) (`rec`
  then `gif`, under 2 MB, throwaway data only) into `notes/assets/<name>.gif` and embed as
  `![[name.gif]]`.

## Check

Run the bundled checker [check_notes.py](check_notes.py) from the project root:

```sh
python3 <this skill dir>/check_notes.py notes
```

Fix every broken link, missing heading, bare `|` in table wikilinks, unreachable/orphan
note, dead-end note, mismatched `# Title`, frontmatter, >60-line note, duplicate embed
name, and Markdown image path before committing.

## The `notes/` folder

```
notes/
  index.md                  project summary, Mermaid map, topic links, last 3 journal notes
  <Title>.md                one note per present part or concept
  decisions/<Title>.md      choices that change what the user sees or uses
  journal/M<n> <Title>.md   what each milestone changed for the user
  assets/<name>.png         embedded screenshots, charts, and GIFs
```

Every note starts with `# <Title>` matching its filename (unique across `notes/`, no
`/ # | [ ] \`, no frontmatter), uses exact-case wikilinks (`[[Title]]`, `[[Title\|label]]`
in tables, `[[docs/guide]]` for repo docs), stays ≤60 lines, describes the present, and
contains zero agent-process detail. Preserve user edits.
