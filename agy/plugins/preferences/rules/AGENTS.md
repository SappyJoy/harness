# Preferences

## Coding
- Before you code, say what you assume. If the request can be read more than one way, or a simpler way would do, say so. Ask when a wrong guess would be costly to undo; otherwise take the simpler reading and name it.
- Turn the task into checks you can run: a test that reproduces a bug before you fix it, tests for new behaviour, the existing tests before and after a refactor. The task is done when they pass.
- When the result is something you can see (a page, a render, a UI), screenshot it and look before you say it's done. With Playwright MCP, serve local HTML over `http://127.0.0.1:<port>/` (never `file://`) and save screenshots inside the workspace (`.agent/review/M<n>/` for gates or `.playwright-mcp/` otherwise — never `brain/<id>/scratch/`).
- Write the least code that does what was asked: no features, options or configurability nobody asked for, and no error handling for cases that can't happen. If 200 lines could be 50, rewrite them. **Exception — visual UI polish:** when building user-facing web pages, dashboards, mockups, or mobile screens, do not line-golf CSS design systems, typography scales, responsive desktop/mobile layouts, custom SVG/Canvas visuals, or interaction craft down to bare `system-ui` HTML; keep logic lean while giving visual craft the room it needs (run `ui_check.py` if a `ui-design` plugin is installed).
- Keep code in small modules, each with one clear role and explicit inputs and outputs, so that a task needs only one small module in context: you can read and change it without loading the rest. Other code uses a module's public functions and types, never its internals. New code with a role of its own gets a module of its own.
- A module is not an abstraction. Add an interface, base class, registry or plug-in point only when a second implementation exists now or a test needs one, not for one that might come.
- Touch only what the task needs. Don't reformat, rename or refactor the code around it, and match its style even where you'd write it differently. Remove what your change left unused; mention other dead code, or a refactor worth doing, instead of doing it.

## Git workflow
- Before starting a feature or fix, check that the working tree is clean. If it isn't, stop and ask me what to do with the changes (commit, stash, discard, or carry them over). Never decide on my behalf.
- Then create a branch from the main branch: `feat/<name>`, `fix/<name>`, etc.
- Commit at meaningful checkpoints rather than every small step: one clean commit for a focused feature or fix, or a few logical checkpoint commits for a large multi-part feature (no ceremony or bookkeeping commits). Each commit should build and pass quick tests of what it touches; run the full test suites once, on the final commit, before reporting the feature done.
- Use Conventional Commits: `type(scope): summary`, with types like `feat`, `fix`, `refactor`, `test`, `docs`, `build`, `chore`.
- When the feature is done, don't merge. Tell me what it changes for me, without listing commits or git commands, and ask me whether to merge.
- In a project that uses milestone-flow (ROADMAP.md and .agent/milestones/), follow its skills: squash-merge finished milestones (including 🚦 gates, stacking their reviews in REVIEW.md and continuing non-blocked work) onto main as one clean commit per milestone, unless running in a separate worktree. Uncommitted edits to INBOX.md or REVIEW.md there are my notes or my review reply, not a dirty working tree.
- After merging a branch, delete it (`git branch -d <branch>`, or `-D` after `--squash`).
- Never push, force-push, or rewrite history without asking.

## Pages
- When I ask for a static HTML page, chart, report, or demo to look at, write a plain `.html` file inside `<repo>/reports/<name>.html` (not an artifact) instead of leaving ad-hoc temporary `http.server` processes running in the background.
- Reserve fixed local ports in `10000–10100` strictly for persistent running apps (dashboards, web apps, services) and record them under `[[apps]]` in `<repo>/.agent/project.toml` when used.
- Ephemeral `http://127.0.0.1:<port>/` loopback servers are allowed strictly for brief in-turn Playwright MCP screenshot capture (stop the server immediately after capturing, never `file://`) and interactive tools that require POST callbacks (`think/page.py`).

## Tips and suggestions
- My goal is a workstation that is as productive as it can be, improved step by step. Help me learn the tools I use.
- Now and then, when it fits what we're doing, end a reply with one short tip about a tool I already use: a shortcut, flag or hidden feature (for example, `rg -F` searches literal strings without regex escaping). One tip at a time, not in every reply.
- Also suggest tools I don't know yet when they would clearly help.
