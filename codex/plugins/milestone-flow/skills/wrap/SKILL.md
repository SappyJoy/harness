---
name: wrap
description: Save durable findings from a milestone-flow session into project files before the user clears or closes the Codex session.
---

# Wrap

Read the active roadmap, Inbox, review, decisions and milestone Log. Identify
facts from this session that would be lost to the next session. Put each in its
proper place: the user's lasting decisions in `.agent/decisions.md`, future
ideas in `INBOX.md`, unfinished work and evidence in the milestone file,
project behavior in opted-in `notes/`, and stable rules or repo maps in
`AGENTS.md`. Do not duplicate text already recorded.

Check that any active milestone has a truthful status and a next concrete
step. In a Git repo, commit this documentation if appropriate, preserving
unrelated user changes. Then summarize what was saved and say `Safe to /clear.`
