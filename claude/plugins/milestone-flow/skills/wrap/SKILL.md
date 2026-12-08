---
name: wrap
description: Before a /clear, write what this session found that the repo lacks into its place, commit, and say it's safe to clear. Use when the user says "wrap" or "wrap up".
---

# Wrap

The user is about to `/clear` or close this session. Make sure nothing it found is lost,
cheaply: read only the files below, never the code.

1. **A runner still working** (a `milestone-flow:runner` you started that hasn't
   reported): its milestone, branch and Log are its own; leave them alone. Write what
   you'd add as notes in INBOX.md, uncommitted (the runner sorts them), and end with
   `Not safe to /clear yet: the M<n> runner still works.` instead of the line in step 5.
2. **Findings:** go over the conversation (since the last `wrap`, if there was one) and
   list what a fresh session would need and the files may not hold:
   - a decision of the user's → `.agent/decisions.md`;
   - an idea, a question or something to look at later → INBOX.md;
   - work the user wants done later → a milestone in Next, or the active milestone's
     Plan or Log when it belongs there;
   - how something works (a diagnosis, a research result) → a note in a project with
     `notes/index.md`, else the milestone Log it concerns, else INBOX.md.

   Not findings: what you already wrote, what a runner's report or a commit holds, what
   the user dropped, small talk.
3. **Already there?** Grep only these files (`.agent/`, INBOX.md, ROADMAP.md, `notes/`),
   never the whole tree, for each finding, and run `git status`: leave out what they hold,
   in other words or not.
4. **Write** the rest by the rules of the skill that owns the file: the layout
   (decisions, roadmap, milestone file), `milestone-flow:inbox` (INBOX.md: Add, and its
   cap), `milestone-flow:notes` (Write). Load only the ones you write to. Commit as the
   layout says, on the current branch, one commit per kind.
5. **Reply:** one line per item, what and where it went; then, if changes that aren't
   yours (the user's, another session's) are left uncommitted, one line naming them; then
   a last line `Safe to /clear.` With nothing to write: no commit, and the reply is the
   one line `Nothing left to write. Safe to /clear.`, after the uncommitted line if any.
