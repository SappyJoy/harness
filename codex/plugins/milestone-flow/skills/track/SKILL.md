---
name: track
description: Explore a separate project question in parallel when the user explicitly asks for a side track, then take or drop its findings.
---

# Side track

Use only when the user explicitly asks for parallel exploration or says
`track <question>`. Give the work a short slug and an isolated Git worktree or
Codex managed worktree. Start a background Codex session with a bounded
question, the relevant project context, and an instruction to write `TRACK.md`
in its worktree. The main session continues its own work. Do not let the track
edit the user's checkout or merge its branch automatically.

For a local CLI session, use `git worktree add -b track/<slug> <path> HEAD`
and run `codex exec -C <path> --sandbox workspace-write <prompt>` in a
persistent shell. Retain its output and session ID for handback. Use the
client's native worktree flow when available.

`TRACK.md` should contain the question, evidence and commands run, the best
answer, its limits, and the change proposed for the main roadmap. Record the
worktree and session identifier in the main milestone Log or `INBOX.md` so a
fresh session can find it. Keep any background process alive only as long as
the track needs; report when it is ready for review.

On `take track <slug>`, read its result and add accepted work to the roadmap
or apply its branch after checking conflicts and tests. On `drop track
<slug>`, preserve the conclusion in the archive or Inbox and remove the
worktree only when it is clean and its session has stopped. Do not remove a
dirty worktree or stop a session still doing useful work.

If background Codex execution is unavailable in this environment, do the
independent research in the current session and save the same `TRACK.md`;
state that it ran sequentially.
