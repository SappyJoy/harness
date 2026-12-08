---
name: wrap
description: Before starting a fresh session, write what this session found that the repo lacks into its place, commit, and say it's safe to clear. Use when the user says "wrap" or "wrap up".
---

# Wrap

The user is about to close or reset this session. Make sure nothing it found is lost,
cheaply: read only the files below, never the code.

1. **A worker still running** (a delegated `self` worker you started that hasn't
   reported): its milestone, branch and Log are its own; leave them alone. Write what
   you'd add as notes in INBOX.md, uncommitted (the worker sorts them), and end with
   `Not safe to clear yet: the M<n> worker still works.` instead of the line in step 5.
2. **Findings:** go over the conversation (since the last `wrap`, if there was one) and
   list what a fresh session would need and the files may not hold:
   - a decision of the user's → `.agent/decisions.md`;
   - an idea, a question or something to look at later → INBOX.md;
   - work the user wants done later → a milestone in Next, or the active milestone's
     Plan or Log when it belongs there;
   - how something works (a diagnosis, a research result) → a note in a project with
     `notes/index.md` (or a `book/glossary.md` / `book/posts/` entry via
     `milestone-flow:book` when the user asked for it in a project with `book/`), else
     the milestone Log it concerns, else INBOX.md.
   - a durable cross-repo lesson that belongs in an installed skill or global rule — a
     recurring coding/debugging pitfall, verification pattern, workflow failure, or
     tool/environment fact (e.g. `preferences`, `milestone`, `gate`, `fleet`) — when not already working inside
     `agy/toolkit` → append it as a modular check-backed entry to the cross-repo
     skill-learning staging queue via [skill_queue.py](../../scripts/skill_queue.py)
     (`python3 ~/.gemini/config/plugins/milestone-flow/scripts/skill_queue.py append --skill <name> --kind <pitfall|verification|workflow|fact> --label <measured|decompiled|inferred|open> --fact "<lesson>" --check "<verifiable check or command>" --evidence "<where>"`;
     never edit `agy/toolkit` branches from another repo — promotion stays strictly gated
     inside `agy/toolkit`).

   Not findings: what you already wrote, what a runner's report or a commit holds, what
   the user dropped, small talk.
3. **Already there?** Grep only these files (`.agent/`, INBOX.md, ROADMAP.md, `notes/`,
   `book/`), never the whole tree, for each finding, and run `git status`: leave out
   what they hold, in other words or not. For shared-skill discoveries, also run
   `python3 ~/.gemini/config/plugins/milestone-flow/scripts/skill_queue.py list --status all` via
   [skill_queue.py](../../scripts/skill_queue.py) so queued or already promoted facts are not
   duplicated.
4. **Write** the rest by the rules of the skill that owns the file: the layout
   (decisions, roadmap, milestone file), `milestone-flow:inbox` (INBOX.md: Add, and its
   cap), `milestone-flow:book` (Write), `milestone-flow:notes` (Write), or
   `skill_queue.py append` (stages into
   `~/.local/state/agy-toolkit/skill-queue.jsonl` without touching `agy/toolkit`). Load only the
   skills you write to. Commit project-file edits as the layout says, on the current branch, one
   commit per kind.
5. **Reply:** one line per item, what and where it went; then, if changes that aren't
   yours (the user's, another session's) are left uncommitted, one line naming them; then
   a last line `Safe to /clear.` With nothing to write: no commit, and the reply is the
   one line `Nothing left to write. Safe to /clear.`, after the uncommitted line if any.
