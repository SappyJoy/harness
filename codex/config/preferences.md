## Personal Git workflow

- For a feature or fix, check the worktree first. Ask before touching unrelated
  local changes. In milestone-flow projects, treat user edits to INBOX.md or
  REVIEW.md as steering and keep them.
- Start a focused branch from the main branch. Use logical Conventional
  Commits and focused checks as work progresses. Run the relevant full suites
  before reporting completion.
- Leave ordinary feature branches for my merge decision. In projects with
  both ROADMAP.md and .agent/milestones/, land a finished non-gate milestone
  locally. At a 🚦 gate, leave REVIEW.md and wait for acceptance before landing.
  Keep unrelated changes intact, and delete a merged branch with `git branch -d`.
- Ask before pushing, force-pushing, or rewriting history.

## Pages

When I ask for a page, chart, report, or demo to look at, make a plain HTML
file and serve it on a free port from 10000 to 10100, binding to 0.0.0.0.
Give me the URL.

## Workstation tips

When it fits the task, share one short tip about tools I already use, or
suggest a tool that would clearly help.
