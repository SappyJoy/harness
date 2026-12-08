---
name: layout
description: The milestone-flow layout contract, with the files, formats and rules for ROADMAP.md, INBOX.md, REVIEW.md, book/, notes/, .agent/project.toml and .agent/. Load it before you create or change any of these files, unless it's already in this conversation.
---

# milestone-flow: project layout contract

Every milestone-flow skill and hook reads and writes only the files below, in the
formats below.

## Two audiences

**Human docs** are for the user. Keep them short and plain: only what the user acts
on or wants to see, no process detail. **Agent docs** are for the agent. The user
doesn't read them, so detail goes there.

| File | Audience | Written by | Size |
|---|---|---|---|
| `ROADMAP.md` | human | agent; the user may edit | one screen, at most 40 lines |
| `INBOX.md` | human | both; the user curates | any |
| `REVIEW.md` | human | agent, only while a review waits for the user | one or two screens per review |
| `.agent/review/` | human, through links in REVIEW.md | agent, only while a review waits | screenshots, demo scripts and recordings, other review files |
| `briefs/<slug>.md` | human | agent, from `think` | about a screen per brief |
| `book/` (`posts/NNN-<slug>.md`, `glossary.md`, `assets/`) | human | agent (opt-in); the user may edit | essay-length per post; living glossary |
| `notes/` | human | agent; the user may edit | about a screen per note |
| `.agent/README.md` | anyone who looks | agent, once | two lines |
| `.agent/project.toml` | agent & tools | agent or user (optional) | short per-repo manifest |
| `.agent/milestones/M<n>-<slug>.md` | agent | agent | any |
| `.agent/decisions.md` | agent | agent | the user's decisions in force, about 12 KB at most |
| `.agent/think/` | agent | agent, from `think` | a hard-choice page's spec and the user's saved answers |
| `.agent/archive/` | agent | agent | any |
| `.agents/worktrees/track-<slug>/TRACK.md` | human | a side track's subagent | about a screen |
| `AGENTS.md` (or `GEMINI.md` / existing `CLAUDE.md`) in the root and in folders with a role | agent | agent, by Finish | short |

A project uses milestone-flow when `ROADMAP.md` and `.agent/milestones/` both exist;
`.agent/milestones/.gitkeep` is tracked, so the folder stays when its last file is archived.
It has notes when `notes/index.md` exists too: notes are opt-in, per project.
It has a Project Book when `book/` (`book/posts/` or `book/glossary.md`) exists: the Project Book is opt-in, per project, and stays strictly human-facing (zero agent-process detail).

The project's own docs (README, `docs/`) are outside this contract, and so are the
project's own rules in `AGENTS.md` (or legacy `CLAUDE.md`). Keep process notes out of them.

Where the rules for a file live: INBOX.md in the `inbox` skill, REVIEW.md and
`.agent/review/` in the `gate` skill, `book/` (opt-in) in the `book` skill, `notes/`
(opt-in) in the `notes` skill, briefs and `.agent/think/` in the `think` skill, side
tracks in the `track` skill. Load that skill before you write the file. Uncommitted
edits to INBOX.md or REVIEW.md are the user's notes and reply, never stray changes, and
never block work. In a milestone-flow project, the top-level orchestrator session
directly edits only these workflow and map files (`ROADMAP.md`, `INBOX.md`, `REVIEW.md`,
`.no-brief`, `.agent/`, `briefs/`, `notes/`, `book/`, and `AGENTS.md`/`GEMINI.md`/`CLAUDE.md`
maps); all code, test, config, and product edits go to a delegated native `self` subagent
(`invoke_subagent(TypeName="self", ...)`).

## ROADMAP.md

These sections, in this order:

```markdown
# <Project name>

<What the project is and why, in one to three sentences.>

## Now

<One to three sentences: what is happening, and what waits on whom.>

## Waiting on you

- [ ] Review M3 — in REVIEW.md; nothing waits for it
- [ ] Review M2 — in REVIEW.md; M5 waits for it (`Wait-for: M2`)
- [ ] Log in to npm: `npm login` — M6 needs it

## Next

- [ ] M4 🚦 <Title> — <what the user will be able to see or do>
- [ ] M5 <Title> — <what the user will be able to see or do>

## Done recently

- [x] M3 <Title> (2026-10-07) — <what the user can see or do now>
```

- One line per milestone: id, 🚦 if it's a gate, title, and its result in terms the
  user can observe (a page, a command, a passing test suite, a file). The detail
  lives in the milestone file.
- `Done recently` keeps the last three. Older ones leave the roadmap; their files are
  in `.agent/archive/`.
- `Waiting on you` lists everything only the user can do: reviews waiting in
  REVIEW.md, and `(you)` steps. Each line gives the command, or where the instructions are, and
  says whether the agent waits for it. The user ticks a line or tells the agent it's done;
  the agent removes done lines. Leave the section out when it's empty.
- Nothing else goes here: no decision lists, no inbox, no history, no sub-tasks.
- Ids are `M1`, `M2`, … in order of creation, never reused.

## Milestone sizing

Size each milestone as a substantial, self-contained vertical deliverable — on the scale
of an Artificial Analysis Coding Agent Index task (full implementation, tests, and real
verification in one runner pass) — not a small to-do item or standalone plumbing step.
Each milestone pays fresh-runner startup, test-suite, and review overhead, so pack real
end-to-end value into one milestone instead of splitting it into micro-milestones.

- **Merge** schema/config/scaffolding, wiring, and tests into the feature milestone they
  serve; never split out separate milestones for "add config", "add types", or "write
  tests" for an unbuilt feature.
- **Split** only at a genuine user-review boundary (a `🚦` gate whose feedback changes
  what comes next), an independent parallel track, or a multi-hour build where an
  intermediate runnable slice materially reduces risk.
- A milestone's `## Plan` lists its logical steps (typically 3–7 concrete slices); if an
  unstarted milestone has only 1–2 tiny edits and no review gate, fold it into the
  milestone before or after it.

## Review gates (🚦)

A gate is a milestone whose result the user reviews asynchronously. The agent squash-merges
it into `main`, stacks its review into `REVIEW.md`, and goes on immediately with Next
(including milestones with `After: M<n>`; `gate` skill's Write). Only milestones that
explicitly declare `Wait-for: M<n>` (or transitive dependents of one) wait for its
review to be accepted.
Gates are how the user steers, and each costs them a review, so keep them few: about one
in every two to four milestones.

The user checks results against what they expect, not designs. Make a milestone a gate
when the user can judge its result by looking at it, and that judgment would change what
comes next:

- the first visible version of a UI, CLI or output format, or a change to how it
  looks or is used;
- an experiment that reached its target, or two rounds with no gain on it (Target
  below);
- a trade-off the target doesn't rank, or a fork in direction where the user's taste
  decides.

Not a gate:

- a data model, file format or storage choice: the agent picks the one that serves the
  goal best and logs it as a ruling, with the option it rejected; the user judges it
  through the first visible result built on it;
- a round of an experiment whose target decides between the options;
- a milestone that extends what an earlier gate settled: another command in the CLI
  style the user has seen, another page in the look they approved;
- refactors, tests, plumbing, performance, bug fixes with a clear expected result.

Anything irreversible, destructive or outward-facing (publish, deploy, delete data) is
a `(you)` step, or the agent stops before it (the `milestone` skill's Stop), never a gate.

If three milestones in a row have no gate, make the third one a gate, so the user
keeps up with the project's shape.

Avoid two gates in a row. Unless the second milestone builds on what the first one's
review could change, drop the first one's gate: the second review covers both. Check
the spacing over all of Next whenever milestones are added, not only the new ones.

**Dependencies (`After:` vs `Wait-for:`).**

- **`After: M<k>[, M<j>]` (merge-order only):** `M<k>` must be done and merged to `main`
  (in `.agent/archive/`) before this milestone starts, because this milestone builds on
  `M<k>`'s merged code or artifacts. Once `M<k>` is merged to `main`, `After: M<k>`
  dependents start immediately — even while `M<k>`'s review still waits in `REVIEW.md`.
- **`Wait-for: M<k>[, M<j>]` (review-approval block, rare):** Use only for rare
  high-rework forks where building before the user accepts `M<k>`'s review would waste
  substantial work. A milestone with `Wait-for: M<k>` (or whose `After:`/`Wait-for:`
  chains through a milestone blocked by `Wait-for:`, an unmerged worktree gate, or an
  open `(you)` blocker) is not started until that review is accepted and merged.

### Target

When an experiment decides between options by measurement (models, methods, parameters),
the project's target decides instead of a review. The target is the user's, in
`.agent/decisions.md`, one section per experiment line (`## Target: <what>` when a
project has several):

```markdown
## Target

- 2026-11-08: expects <what the user wants to see, in their words>
- metrics, in order: <the first and which way is better>, <the second>, …
- hard limits: <bounds no option may break: time, memory, size, cost>
```

The agent picks the option that keeps every hard limit and is best on the first metric,
the next one breaking a tie (a difference within run-to-run noise is a tie); logs each
option's numbers as a ruling; and keeps the runner-up so it can be switched back (a
setting, or a tag `M<n>-runner-up` on its last commit; the ruling says which). An
experiment with no target is a gate, and the `roadmap` skill asks for one.

## .agent/milestones/M<n>-<slug>.md

One file per milestone that isn't done.

```markdown
# M4 🚦 <Title>

Status: planned | active | review | done
Branch: feat/<slug>
After: M<n>[, M<k>]     (optional: merge-order only — starts once merged to main, even while their reviews wait)
Wait-for: M<n>[, M<k>]  (optional, rare: review-approval block — waits until those gates' reviews are accepted)
Ceiling: none | <n>x  (optional: raises its runner's ceiling; see the milestone skill, step 1)

## Goal

<Why this milestone, in one paragraph.>

## Result

<What the user will be able to see or do: the observable acceptance criteria.>

## Checks

<A gate only, from the evaluator's planning pass at Start: each Result line, the command or
output that will check it, and what it still needs.>

## Gate

<Yes or no, and why.>

## Plan

- [ ] <step>
- [ ] (you) <a step the agent can't or mustn't do: see the `(you)` rule below>

## Log

- 2026-10-07: <progress, problems>
- 2026-10-07 (ruling): <what the agent decided> — <why> — <cost if wrong>
```

Mark a step `(you)` only if the agent cannot or must not do it: sudo or root, logins and
keys, a choice or review, a paid run to approve, a device or session of the user's,
anything in another project, a push or publish. Commands the agent wrote for this machine
(a `make` target, running a local build script) are not `(you)` steps:
the agent runs them and logs it. The agent never pushes unless told in that message.
The agent leads the user through a `(you)` step with the exact command or words, lists it
under Waiting on you in ROADMAP.md, and goes on with work that doesn't need it; it stops
only when nothing else can go on. If the user says to do a `(you)` step for them and it
is not sudo or a login, the agent does it.

A ruling is a judgment call the agent made without asking, where the goal and plan didn't
settle the question. It goes in the Log with `(ruling)`, nowhere else: the gate lists the
rulings of the milestones since the previous gate from their Logs so the user can
overturn them. A ruling that sets a convention later work must follow also goes to the
`AGENTS.md` (or legacy `CLAUDE.md`) of the folder it concerns.

## .agent/decisions.md

The user's decisions in force: what they decided, grouped by topic, one short bullet each
with its date. Small enough (about 12 KB) that every session reads it whole at Start.

```markdown
# Decisions in force

## <Topic>

- 2026-10-07: <decision> — <why, if it isn't obvious>
```

- Only the user's decisions, from chat, the Inbox or a review's answers. The agent's
  rulings are in the milestone Logs, not here.
- When a decision is replaced, edit its bullet in place and give it the new date; git
  keeps the old one. A decision that says the same as another is merged into it. Past
  the size, merge and shorten before adding.
- A project with an old append-only log (dated `(user)` and `(ruling, M4)` entries) is
  converted by the `roadmap` skill's Tidy.

## AGENTS.md maps

A project has maps when its root `AGENTS.md` (or `GEMINI.md` / legacy `CLAUDE.md`) has a
`## Map` section. The milestone skill's Finish step keeps them current, on the branch;
the user does nothing.

- **Root `AGENTS.md`:** the project's own rules stay as written, plus `## Map`: the parts
  and "to change X, open Y", the commands (build, test, run), the rules that bite.
- **An `AGENTS.md` in each folder with a role of its own** (a package, an app, a tool, a
  plugin): its job, its public entry points, its test command, what it may not import,
  its traps. It imports the folder's README with `@README.md` instead of repeating it.
- Short, about 30 lines for a folder and a screen for the map. No process detail: no
  plans, milestones or decision history. Conventions later work must follow belong here,
  in the folder they concern.

## .agent/project.toml

Optional per-repo manifest for cover images, Project Book language, fixed persistent app
ports, explicit reports, and visual identity.
Omit any field you don't need; `check_book.py` validates it alongside `book/`.

```toml
name = "My Project"                    # optional display title override
status = "active"                      # optional: active | paused | archived
group = "personal"                     # optional: personal | work
summary = "One-line project summary"   # optional card summary
image = "book/assets/cover.png"        # optional raster cover (or bundled covers/cover-01.webp)
book_lang = "ru"                       # optional Project Book prose language: "ru" | "en"
narrative_book = "docs/book/index.html" # optional legacy standalone HTML book path

[[apps]]                               # persistent running apps only
name = "Dashboard"
url = "http://127.0.0.1:10031/"
port = 10031                           # fixed port in 10000–10100 (optional health_url)

[[reports]]                            # optional; reports/**/*.html & docs/reports/**/*.html auto-discover
path = "reports/quarterly-audit.html"
name = "Quarterly Audit"

[theme]                                # optional visual theme metadata
preset = "quantitative-essayist"
accent = "#3C468A"
accent_dark = "#9CA8F5"
font_pair = "cormorant-onest"
header_style = "broadsheet"            # broadsheet | monograph | dispatch | atelier
tagline = "Systematic engineering notes"
```

- `[[apps]]` ports belong strictly to persistent running servers in `10000–10100`;
  static HTML reports live in `reports/<name>.html`.
- `links` (optional `{ label = "https://..." }` table or `[[links]]` array with `name`
  and `url`) records external links for the project.

## .agent/archive/

Finished milestone files, with their reviews, plus anything else moved out of the
live files. The agent reads it only when it needs history.

## .agent/README.md

```markdown
Working files for milestone-flow. You don't need to read them:
ROADMAP.md, INBOX.md and REVIEW.md are your side.
```

## Commits

If the project is a git repository:

- Standalone doc operations outside an active milestone branch (`inbox`, `roadmap`,
  `book`, `notes`, `think`, `gate` replies on `main`) commit as `docs(roadmap): …`,
  `docs(inbox): …`, `docs(book): …`, `docs(notes): …`, `docs(brief): …`,
  `docs(review): …` or `docs(map): …`.
- On an active milestone branch (`feat/<slug>`), drop standalone ceremony commits
  (`start M<n>`, `plan checks`, `mark build steps complete`, standalone `docs(map)`).
  Keep `Status: active`, `Now`, `## Checks`, and Plan ticks in the working tree so they
  land in meaningful checkpoint commits (working implementation + tests, review fixes if
  any, and Finish/review), then **squash-merge** the branch into `main` as one clean
  commit per milestone (`git merge --squash <branch>` + `git commit` + `git branch -D <branch>`).

A separate worktree session hands its branch off with the trailer `Ready-to-land: M<n>`
on the branch's last commit so the main checkout can squash-merge it.
