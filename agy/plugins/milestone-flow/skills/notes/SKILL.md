---
name: notes
description: Project notes in a milestone-flow project, the small linked Markdown notes in notes/ the user reads in nvim and the browser. Seeds them for a project from its docs, updates them when a milestone finishes, and writes a note when the user asks. Use when the user wants notes for a project, asks for a note ("write a note on…", "note how X works"), or a milestone that changed the project is about to merge.
argument-hint: "[what the note is about]"
---

# Notes

First load the layout contract with the `milestone-flow:layout` skill, unless it's
already in this conversation. The rules for the notes are in the section **The notes/
folder** below (the contract only points to it). Follow them
exactly.

Arguments: $ARGUMENTS

Pick the mode:

- **Seed**: there is no `notes/index.md`, and the user asked for notes.
- **Update**: a milestone is about to finish (the `milestone-flow:milestone` skill
  sends you here), in a project with `notes/index.md`; or, outside a milestone, you
  changed something the notes describe.
- **Write**: the user asks for a note on something, in a project with notes.

Without `notes/index.md` and without the user asking for notes, write none: notes are
opt-in.

## Seed

1. Read what the project already says about itself: README, `AGENTS.md` (or legacy `CLAUDE.md`), `docs/`,
   ROADMAP.md, `.agent/decisions.md`, the milestone files in `.agent/milestones/` and
   `.agent/archive/`, and the top of the source tree. Read every line of the docs you
   seed from.
2. Find the parts: what the user would name when they explain the project to someone
   (a tool, a machine, a page, a module, a format). Each gets a topic note.
3. Write the notes: the index with its map, a topic note per part, a decision note
   for each user decision that still holds and each ruling that changes what the user
   sees, and a journal note per finished milestone (from its file; a few lines for old
   ones) and per milestone under way with work done, active or in review (what the
   user has so far, and what they'll get when it's done), and for work from before
   the project had milestones, as the notes/ folder section says. Merge decisions that were made
   in several steps into one note.
   Draw and collect the pictures (below) as you write, and link the docs a note
   copies from.
4. Copy facts; don't move them. The project's own docs stay as they are unless the
   user asked for them to move into the notes. When they move out of an `AGENTS.md` (or legacy `CLAUDE.md`), it
   keeps its working rules, its warnings ("never…", "only with…") and the date its
   facts were verified, and gets an index: one line per topic note saying what facts
   it holds, and one line each for `decisions/` and `journal/`. The agent then reads
   only the note a task needs. Rules and plan steps that send facts to the old doc
   now point at the notes. Check by script that every fact landed: list each code
   span, path, version and number of the old text that no note holds, and read each
   miss. Then read the old text once more, line by line, for facts in plain words.
5. Check (below), commit as `docs(notes): seed the project notes`, and reply with how
   many notes there are of each kind, and how to look at them (below).

## Update

At the end of a milestone, before its review or merge, on its branch:

1. See what changed since the last journal note was written
   (`git log -1 --format=%H -- notes/journal`, or the seed's commit before the
   first): `git diff --stat <it>..HEAD`, the changes to `.agent/decisions.md`
   since (`git diff <it>..HEAD -- .agent/decisions.md`: the user's decisions are edited
   in place), and the milestone file (Result, Log, with its `(ruling)` lines). Work done in another repo shows only in the Log and
   that repo's commits.
2. Rewrite each topic note whose subject changed, so it reads true today. Add a note
   for each new part, and link it from the index (or its group's note) and from the
   parts it connects to.
   Remove the notes of parts that are gone, and every link to them (in a journal
   note, the link becomes plain text). When you rename a note, its links follow. If
   `AGENTS.md` (or legacy `CLAUDE.md`) indexes the notes, its index follows every note added, removed or
   renamed, and every topic note whose facts changed.
   Redraw the pictures of what changed (below): a diagram that no longer matches, a
   screenshot of a page that looks different now.
3. Add a decision note for each new user decision, and for each ruling that changes
   what the user sees or uses. When a decision replaces an older one, rewrite the
   older note to say what replaced it, and link the two.
4. Write the milestone's journal note, or rewrite it if a review sent the milestone
   back or the seed wrote a "so far" one: the date, what changed for the user, and
   links to the previous journal note, to every note this step touched and to its
   decision notes. Show what the user can
   see now: a screenshot, a recording or a chart from the milestone (its review's
   screenshots and its demo GIF, too), where it has one.
5. Bring the index up to date: its map, its list of notes, and the last three journal
   notes.
6. Check (below). When updating notes during milestone Finish, leave them uncommitted on
   the branch so they fold into the Finish commit; outside a milestone, commit as
   `docs(notes): <what changed>`.

A milestone that changed nothing the notes describe (a refactor, a test) still gets
its journal note, a line or two long. Outside a milestone, leave out the milestone
file and the journal note, and commit as `docs(notes): <what changed>`.

## Write

Write the note the user asked for, by the rules of the notes/ folder section: a topic or decision note,
linked from the index or the notes it relates to (and `AGENTS.md`'s index, if it has
one), and linking on. If a note on the subject exists, rewrite that one. Check
(below), commit as `docs(notes): …`, and reply with the note's title and how to open
it.

## Pictures

The notes show before they tell (the rules of the notes/ folder section). Look for what each note can
show, and make it:

- **A diagram:** parts and how they connect, a flow, a timeline: a `mermaid` block.
- **A chart:** numbers from results, logs or a benchmark: a Mermaid `xychart-beta`
  (bars or lines) in the note, so it stays text you can diff.
- **A page:** open it with the playwright tools (serve a local file over
  `python3 -m http.server` and open `http://127.0.0.1:<port>/`; they refuse `file://`)
  and save screenshots under `notes/assets/` inside the workspace (never
  `brain/<id>/scratch/`), at a size that reads well in the note: about 1200 px wide.
- **A terminal or TUI:** a recording of it in motion: a demo script run by the gate
  skill's `demo.sh` (`../gate/demo.sh` from this skill's base directory; `rec`, then
  `gif`; the gate skill has the recipe), against throwaway
  data, embedded as `![[name.gif]]`. A gate's review makes the demo, so the gate skill
  adds it to the journal note; at other milestones record one only where it shows
  something the text can't. A still is one frame of the GIF (`ffmpeg -i name.gif -update 1
  name.png` keeps the last screen; with `-vf "select=eq(n\,<frame>)" -frames:v 1` before
  `-update 1` it takes the frame with that number). Without `asciinema` and `agg`,
  show the output as a code block.
- **What's already there:** screenshots in `.agent/review/` and
  `.agent/archive/M<n>-review/`, images in the project's docs.

Save images in `notes/assets/` with names that say what they show
(`notes-graph.png`, `typer-results.gif`), unique across `notes/`, and embed them as
`![[name.png]]`. Shrink a big PNG (`magick in.png -resize 1200x\> out.png`). A
picture of a work project shows only what the note needs, never secrets or private
data.

## Check

Run the checker from this skill's base directory (the folder this file is in):

```sh
python3 <base directory>/check_notes.py notes
```

It lists every link that leads nowhere or to a missing heading (to a note, an embedded file or a doc), link in a table with a bare `|`, note
nobody links to or the index can't reach, note that links to no other, wrong first
line, frontmatter, note over 60 lines, embed whose name two files have, and Markdown
image with a path. Fix them all, then read the index and the notes you changed once more as the
user would: short, plain, and about the present.

## How the user looks at them

- In the browser: `notes` in the repo starts a local site with the link graph,
  backlinks, hover previews and search, and opens it, with the repo's docs next to the
  notes. It reloads when a note changes; docs catch up at the next `notes`.
  The first `notes` on a machine installs Quartz: several minutes, from GitHub.
- In nvim: `<leader>p` keys: `pi` the index, `pf` find a note, `pg` grep the notes,
  `pb` backlinks, `pn` a new note, `pj` the latest journal note, `po` this note in the
  browser. Enter follows a link.

## The notes/ folder

Small linked Markdown notes that show the user how the project hangs together: what
it is made of, why it is that way, and what each milestone changed. The user follows
the project through them while the agent drives the work, in their editor and in the
browser, which adds the link graph, backlinks, hover previews and search. The agent
writes and updates them (the `milestone-flow:notes` skill); the user may edit any
note, and the agent keeps their changes.

```
notes/
  index.md                  the project in a few lines, a map of its parts, links on
  <Title>.md                one note per part or concept
  decisions/<Title>.md      one note per decision that changes something for the user
  journal/M<n> <Title>.md   one note per milestone with work done
  assets/<name>.png         screenshots, charts and recordings the notes embed
```

Every note:

- Starts with `# <Title>`, the same words as its file name (spaces are fine), and has
  no frontmatter. File names are unique across `notes/`, so a link needs only the
  title. A title has none of `/ # | [ ] \`: they break a link or a path.
- Links with wikilinks: `[[Title]]`, `[[Title|other words]]`, `[[Title#Heading]]`,
  with the title's exact case; a link with a folder gives it from inside `notes/`:
  `[[decisions/Title]]`. In a table, the pipe is escaped: `[[Title\|other words]]`. Every note can be reached from the
  index by links, and links on to the notes it relates to. Link generously: links
  are how the user moves around.
- Is about a screen long, 60 lines at most. Split a note that grows past that into
  linked notes.
- Describes the present. When something changes, rewrite the note so it reads true
  today; don't append dated updates. History is the journal's and git's.
- Has no process detail (plans, checklists, rulings that change nothing the user
  sees): that stays in `.agent/`.
- Shows before it tells: more pictures, fewer words. Each topic and journal note gets
  a picture where one exists or can be made, and its text says only what the picture
  can't. Not enforced: a note with nothing to show stays text.
  - A Mermaid diagram (a `mermaid` code block) for parts and how they connect, a
    flow, a timeline, a state machine; `xychart-beta` for numbers, such as a
    benchmark's results. About 12 nodes or bars at most. Draw a flowchart top-down
    (`flowchart TD`): the browser's text column is narrow, and a wide diagram shrinks
    to fit it.
  - An image in `notes/assets/` for what the user sees: a screenshot of a page, a
    terminal or a TUI, a recording of it in motion (a GIF), a chart the project
    renders. Embedded as `![[name.png]]` by its file name, which is unique across
    `notes/`; a Markdown `![](path)` with a folder breaks in the browser. Keep each
    file small: a PNG under about 300 KB, a GIF under about 2 MB.
- Links the project's own docs where they say more: `[[docs/guide]]`, `[[README]]`,
  by the path from the repository's root, without `.md`. The `notes` command serves
  every tracked Markdown file and image of the repository next to the notes, except
  `.agent/` and agent instruction files (`CLAUDE.md`, `CLAUDE.local.md`, `AGENTS.md`, `GEMINI.md`),
  so these links open in the browser too. A note's own files win over a doc at the
  same path.

**index.md** is titled with the project's name: one to three sentences on what the
project is, a Mermaid map of its parts, every topic note with a few words each
(grouped under headings when there are many), and links to the decision notes and the
last three journal notes. When the index outgrows a screen, a group of its notes
(some topic notes, or the decision notes) gets a note of its own that lists them, and
the index links to that note instead.

**Topic notes**, one per part (a component, a tool, a machine, a page) or concept (a
format, a rule the user cares about): what it is, how it works now, where it lives
(paths, commands), and links to the parts it connects to and the decisions that shaped
it.

**Decision notes** (`decisions/`) cover the user's decisions and the rulings that
change something the user sees or uses. Titled with the decision as a short phrase:
what was chosen, when and by whom (you, the agent, or the agent's proposal you agreed to),
why, what follows for the user (what they can and can't do now, what changing it later
would cost), and links to the notes it affects and its milestone's journal note, if a
milestone made it. `.agent/decisions.md` stays as it is: its short bullets tell the agent
the user's preferences, the decision notes help the user remember and explain the
consequences.

**Journal notes** (`journal/`), one per milestone, written when it finishes and titled
`M<n> <milestone title>` without the 🚦 (and reworded where it has a character a
title can't): the date, what changed for the user in a few bullets, and links to the
previous journal note, the one with the next lower number (the first one links to
the index), to every note the milestone added or changed and to its decision notes.
Unlike the other notes they stay as written once their milestone is done, except
their links: a link follows a renamed note, a link to a removed note becomes plain
text, and when a milestone finishes after a higher-numbered one, the previous link of
the note numbered next above it moves to it. A gate's review links its journal note.
When notes are seeded while a milestone is under way and has done work, it gets a
journal note too, saying what the user has so far and what they will get when it's
done; it is rewritten when the milestone finishes. Work from before the project had
milestones (phases, an old plan) gets journal notes too, numbered below its first
milestone, or as one note `M0 Before milestones`.
