---
name: roadmap
description: Start, convert or tidy a project roadmap in the milestone-flow layout (short ROADMAP.md, INBOX.md, agent docs in .agent/). Use when the user describes a new project or problem and wants a plan or roadmap, or asks to clean up, shorten, archive or convert an existing ROADMAP.md.
argument-hint: "[problem description]"
---

# Roadmap

First load the layout contract with the `milestone-flow:layout` skill, unless it's
already in this conversation. It defines every file and format named below.

Arguments: $ARGUMENTS

Pick the mode:

- **Start**: there is no ROADMAP.md.
- **Convert**: ROADMAP.md exists but doesn't follow the contract (long phases, an
  Inbox or Decisions section inside it, no `.agent/milestones/`).
- **Tidy**: the project already follows the contract.

## Start

1. Understand the problem from the arguments, the conversation, and any code and docs
   already in the project. Search `.agent/archive/` and `.agent/decisions.md` (grep_search and read_file tools, files in the working tree, never git aimed at another folder) for the
   problem's key words (a new plan in a project with history) and quote what earlier
   milestones learned, dead ends and numbers, in the Goal of the milestones it concerns. If the problem is unclear (the target, the metric or the
   data is in doubt) and no `briefs/` file covers it, ask first, in one line, whether to
   think it through with the `milestone-flow:think` skill; on yes, do that, and plan from
   its brief. Otherwise ask only what blocks a sensible first plan: at most three
   questions, in one message. When the problem is an experiment (options decided by
   measurement), one of them asks for the target, unless the brief gives it: what the
   user expects, the metrics in order, the hard limits (the contract's Target). Decide
   everything else yourself, data models and formats included, and record each such
   decision as a ruling in the Log of the milestone it concerns.
2. Cut the work into milestones. Each one ends in something the user can see or try
   (a page, a command, a test suite, a file) and fits one focused session. Plan three
   to seven. Further ideas go to the Inbox, not the roadmap.
3. Mark gates by the contract's rules. The first milestone with a visible result is
   almost always a gate. Give a milestone `After: M<k>` when it builds on M<k>'s result
   (the contract's Depends), above all on a gate's; leave it out when it doesn't, so it
   can go on while that gate's review waits.
4. Write:
   - `ROADMAP.md`;
   - `INBOX.md` from the `inbox` skill's template, with any parked ideas from the
     conversation;
   - `.agent/README.md`;
   - an empty `.agent/milestones/.gitkeep`;
   - `.agent/milestones/M<n>-<slug>.md` for every milestone, `Status: planned`;
   - `.agent/decisions.md` with the user's decisions from the conversation, by topic;
     your rulings go to the Log of the milestone they belong to; the target, if any,
     under `## Target`;
   - the AGENTS.md maps, as Maps below says.
5. Commit, as the contract says.
6. Reply with the Next section as written, plus the one or two rulings the user is
   most likely to overturn. Don't repeat the rest of the files.

## Convert

Move content; never drop it. Old roadmaps can be long: read every line before you
write anything.

1. `git mv` (or copy, outside git) the old roadmap to
   `.agent/archive/roadmap-before-conversion.md`. It stays there as the full record.
   Commit the moves (this one and any detail files below) on their own, before
   changing the files, so `git log --follow` keeps each file's history.
2. Build the new files from it:
   - description → ROADMAP.md's description. Current state → Now, in one to three
     sentences; the rest of the old Now goes to the Log of the milestone it's about;
   - open phases or milestones → Next, each with a milestone file holding its detail.
     Keep the old numbers as ids where they're unique (Phase 6 → M6), so the user
     recognizes them. Mark gates by the contract's rules;
   - a phase or milestone that already has its own detail file (`phases/06-….md`,
     `docs/plan-….md`) → `git mv` that file to its milestone file and put the
     contract's header on top (title, Status, Branch, Goal, Result, Gate, and a Plan
     made of its open items). Keep the old body below the header, word for word;
   - work that waits on the user (an "on hold" or "blocked on me" list) → one line
     per item under Waiting on you, saying whether Qwen waits for it. Its detail
     goes to the milestone it belongs to as `(you)` steps, or to a milestone file of
     its own;
   - finished work → the last three in Done recently, nothing else. If the old
     roadmap lists none, leave the section out rather than guess;
   - an inbox section → INBOX.md, word for word;
   - decisions → `.agent/decisions.md`: an old log with dated entries is converted as
     Tidy says; a short list of decisions is kept, grouped by topic, dates kept;
   - durable facts about the project → leave them where they are if they already
     live elsewhere (README, AGENTS.md); otherwise leave them in the archived copy and
     add a Qwen note to the Inbox saying so (the inbox skill's cap of ten applies).
3. Check line by line, with a short script if the roadmap is long: every open item,
   sub-item and note of the old roadmap is in a new file, word for word or in a
   milestone file's detail. Name anything you couldn't place.
4. Look for process rules in the project's AGENTS.md and README that describe the old
   layout: where decisions, inbox notes or phase files go, what to delete when an item
   is done, where the user's commands go. They would contradict the new layout in
   every session. Show each with a replacement that points to milestone-flow (for
   example "Roadmap, Inbox, decisions and milestone files follow milestone-flow:
   ROADMAP.md, INBOX.md, .agent/"), and change them only after the user's OK. Leave
   rules about the work itself alone. Until the user answers, keep a line under
   Waiting on you ("OK the AGENTS.md process rules: say 'update AGENTS.md's process
   rules'"), and the proposed replacements in the Log of the active milestone, so the
   question survives the session.
5. Commit, and reply with the new Now and Next sections, the process rules from step 4
   if any wait for the user's OK, and INBOX.md's length. If it runs past two screens,
   offer to name the notes that look done or stale, for the user to delete.

## Tidy

1. Milestones that are done but still listed in Next or still in
   `.agent/milestones/`: set `Status: done`, add them to Done recently, `git mv` the
   files to `.agent/archive/`.
2. Keep three entries in Done recently; drop the oldest from the roadmap. Their files
   are already in the archive.
3. Bring Now and Waiting on you up to date from git log, the milestone files and
   REVIEW.md.
4. Anything in ROADMAP.md the contract doesn't allow, or more than 40 lines: move the
   content where it belongs (milestone file, decisions, Inbox, archive).
5. Every Next item has a milestone file, and every file in `.agent/milestones/` is in
   Next.
6. Re-check the gate rules, including three milestones in a row without a gate, and
   the `After:` lines: add the missing ones as Start step 3 says, and drop one whose
   milestone doesn't build on it.
7. **Maps:** if the root AGENTS.md has no `## Map`, seed the AGENTS.md maps (Maps
   below).
8. **Old decisions.md:** if it is an append-only log (dated `(user)` and `(ruling)`
   entries) or too big to read whole, convert it (Decisions below).
9. Commit, and reply in two or three lines with what changed.

## Maps

Seed the AGENTS.md files the layout's AGENTS.md section describes, in Start (once the
code exists), Convert and Tidy, when the root AGENTS.md has no `## Map`:

1. Read the project's own docs and the top of its source tree; find the folders with a
   role of its own.
2. Add `## Map` to the root AGENTS.md, creating the file if there is none, and leave
   the project's own rules in it as they are. If the root AGENTS.md is long (past
   about 150 lines) say so, and propose moving what's for one folder into that folder's
   file.
3. Write a short AGENTS.md in each such folder, importing its README (`@README.md`)
   where it has one. Copy facts from the code and docs; invent none.
4. Commit as `docs(agents): seed the AGENTS.md maps`.

## Decisions

Convert an old append-only decisions.md to the decisions in force. Before any change,
print the start-cost meter (`python3 ${CLAUDE_PLUGIN_ROOT}/scripts/start_cost.py`)
so a later gate can compare; save its output in the conversion commit's message or in
`.agent/archive/start-cost-before.txt`.

1. `git mv .agent/decisions.md .agent/archive/decisions-before-conversion.md` and
   commit that alone, so its history follows.
2. Read every entry. Write the new `.agent/decisions.md` (layout format): keep every
   user decision that still binds, grouped by topic and merged where several say the
   same; drop a decision only when a later one replaced it. A ruling that set a
   convention later work must follow goes to the AGENTS.md of the folder it concerns;
   other rulings stay in the archived file.
3. List each dropped user decision with what replaced it, in a file or the reply: the
   user checks it, because a dropped decision is lost silently. Check by script that
   every dated user entry is either kept (its date and key words are in the new file)
   or on that list.
4. Commit as `docs(roadmap): convert decisions.md to decisions in force`.
