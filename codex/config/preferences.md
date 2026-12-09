## Personal Git workflow

- For a feature or fix, check the worktree first. Ask before touching unrelated
  local changes. In milestone-flow projects, treat uncommitted user edits to
  `INBOX.md` or `REVIEW.md` as steering and keep them.
- Start a focused branch from the main branch. Use logical Conventional Commits
  and focused checks as work progresses (no ceremony or bookkeeping commits).
  Run the relevant full suites once before landing or reporting completion.
- Leave ordinary feature branches for my merge decision. In projects with both
  `ROADMAP.md` and `.agent/milestones/`, squash-merge each finished milestone
  (including `🚦` gates, stacking its review into `REVIEW.md` and continuing
  non-blocked work unless `Wait-for:` or a `(you)` step pauses) onto `main` as
  one clean commit (`git merge --squash <branch>` + `git commit`), unless
  running in a separate worktree. Keep unrelated changes intact, and delete a
  merged branch (`git branch -d`, or `-D` after `--squash`).
- Ask before pushing, force-pushing, or rewriting history.

## Pages

When I ask for a page, chart, report, or demo to look at, make a plain HTML
file and serve it on a free port from 10000 to 10100, binding to 0.0.0.0.
Give me the URL.

## Workstation tips

When it fits the task, share one short tip about tools I already use, or
suggest a tool that would clearly help.
