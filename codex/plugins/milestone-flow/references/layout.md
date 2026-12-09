# Milestone-flow project layout contract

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
| `REVIEW.md` | human | agent, only while one or more reviews wait | one or two screens per review |
| `.agent/review/` | human, via links in `REVIEW.md` | agent, only while a review waits | screenshots, demo scripts and recordings, review files |
| `briefs/<slug>.md` | human | agent, from `think` | about a screen per brief |
| `notes/` | human | agent (opt-in); the user may edit | about a screen per note |
| `.agent/README.md` | anyone who looks | agent, once | two lines |
| `.agent/milestones/M<n>-<slug>.md` | agent | agent | any |
| `.agent/decisions.md` | agent | agent | user decisions in force, about 12 KB at most |
| `.agent/think/` | agent | agent, from `think` | hard-choice page spec and saved answers |
| `.agent/archive/` | agent | agent | any |
| `.agents/worktrees/track-<slug>/TRACK.md` | human | side track subagent | about a screen |
| `AGENTS.md` (or legacy `CLAUDE.md`) in root and role folders | agent | agent, by Finish | short |

A project uses milestone-flow when `ROADMAP.md` and `.agent/milestones/` both exist;
`.agent/milestones/.gitkeep` is tracked, so the folder stays when its last file is archived.
It has notes when `notes/index.md` exists too: notes are opt-in, per project.

The project's own docs (`README.md`, `docs/`) are outside this contract, and so are the
project's own rules in `AGENTS.md` (or legacy `CLAUDE.md`). Keep process notes out of them.

Uncommitted edits to `INBOX.md` or `REVIEW.md` are the user's notes and review reply,
never stray changes, and never block work. In a milestone-flow project, the top-level
orchestrator session directly edits only these workflow and map files (`ROADMAP.md`,
`INBOX.md`, `REVIEW.md`, `.no-brief`, `.agent/`, `briefs/`, `notes/`, and
`AGENTS.md`/`CLAUDE.md` maps); all code, test, config, and product edits go to a
delegated `milestone-runner` subagent (`orchestrator_guard.py` enforces this on `apply_patch`).

## `ROADMAP.md`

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

- One line per milestone: id, `🚦` if it's a gate, title, and its result in terms the
  user can observe (a page, a command, a passing test suite, a file). Detail lives in
  the milestone file.
- `Done recently` keeps the last three. Older ones leave the roadmap; their files are
  in `.agent/archive/`.
- `Waiting on you` lists everything only the user can do: reviews waiting in
  `REVIEW.md`, and `(you)` steps. Each line gives the command or location and says
  whether the agent waits for it. Leave the section out when it is empty.
- Nothing else goes here: no decision lists, no inbox, no history, no sub-tasks.
- Ids are `M1`, `M2`, … in order of creation, never reused.

## Milestone sizing

Size each milestone as a substantial, self-contained vertical deliverable — on the scale
of an Artificial Analysis Coding Agent Index task (full implementation, tests, and real
verification in one pass) — not a small to-do item or standalone plumbing step. Each
milestone pays fresh-runner startup, test-suite, and review overhead, so pack real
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

## Review gates (`🚦`)

A gate is a milestone whose result the user reviews asynchronously. The agent
squash-merges it into `main`, stacks its review into `REVIEW.md`, and goes on immediately
with `Next` (including milestones with `After: M<n>`). Only milestones that explicitly
declare `Wait-for: M<n>` (or transitive dependents of one) wait for its review to be
accepted. Keep gates sparse: about one in every two to four milestones.

The user checks results against what they expect, not internal designs. Make a milestone
a gate when the user can judge its result by looking at it, and that judgment would
change what comes next:

- the first visible version of a UI, CLI or output format, or a change to how it looks or
  is used;
- an experiment that reached its target, or two rounds with no gain on it (`Target`
  below);
- a trade-off the target doesn't rank, or a fork in direction where the user's taste
  decides.

Not a gate:

- a data model, file format or storage choice (pick the best option and log it as a
  ruling with the rejected alternative; the user judges it through the first visible
  result built on it);
- a round of an experiment whose target decides between options;
- a milestone extending what an earlier gate settled;
- refactors, tests, plumbing, performance, or bug fixes with a clear expected result.

Anything irreversible, destructive, or outward-facing (publish, deploy, delete data) is
a `(you)` step or requires explicit authorization, never a gate.

If three milestones in a row have no gate, make the third one a gate so the user keeps
up with the project's shape. Avoid two gates in a row unless the second builds on what
the first's review could change; check spacing over all of `Next` whenever milestones
are added.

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
the project's target decides instead of a review. Record it in `.agent/decisions.md`, one
section per experiment line (`## Target: <what>` when several):

```markdown
## Target

- 2026-11-08: expects <what the user wants to see, in their words>
- metrics, in order: <the first and which way is better>, <the second>, …
- hard limits: <bounds no option may break: time, memory, size, cost>
```

Pick the option that keeps every hard limit and is best on the first metric (next metric
breaks ties within noise), log each option's numbers as a ruling, and keep the runner-up
reversible (a setting or a `M<n>-runner-up` tag; the ruling says which).

## `.agent/milestones/M<n>-<slug>.md`

One file per milestone that isn't done:

```markdown
# M4 🚦 <Title>

Status: planned | active | review | done
Branch: feat/<slug>
After: M<n>[, M<k>]     (optional: merge-order only — starts once merged to main)
Wait-for: M<n>[, M<k>]  (optional, rare: waits until those gates' reviews are accepted)

## Goal

<Why this milestone, in one paragraph.>

## Result

<What the user will be able to see or do: the observable acceptance criteria.>

## Checks

<A gate only, from milestone-evaluator's planning pass at Start: each Result line, the
command or output that will check it, and what it still needs.>

## Gate

<Yes or no, and why.>

## Plan

- [ ] <step>
- [ ] (you) <a step the agent can't or mustn't do>

## Log

- 2026-10-07: <progress, problems>
- 2026-10-07 (ruling): <what the agent decided> — <why> — <cost if wrong>
```

Mark a step `(you)` only if the agent cannot or must not do it: sudo/root, logins and
keys, a choice or review, a paid run to approve, a user device/session, anything in
another project, a push or publish. Commands the agent wrote for this machine (`make`
targets, merging local branches) are not `(you)` steps. Never push unless asked in that
message.

A ruling is a judgment call made without asking where Goal and Plan didn't settle it.
Record it in `## Log` with `(ruling)`, nowhere else; gates surface rulings since the
previous gate. A ruling setting a durable convention also goes to the relevant `AGENTS.md`.

## `.agent/decisions.md`

The user's decisions in force, grouped by topic, one short dated bullet each (about 12 KB
cap so every session reads it whole at Start):

```markdown
# Decisions in force

## <Topic>

- 2026-10-07: <decision> — <why, if not obvious>
```

Only the user's decisions go here (from chat, Inbox, or review answers). When a decision
is replaced, edit its bullet in place with the new date; merge duplicates before adding.

## `AGENTS.md` maps

A project has maps when its root `AGENTS.md` (or legacy `CLAUDE.md`) has a `## Map`
section. Milestone Finish keeps them current on the branch.

- **Root `AGENTS.md`:** existing project rules stay as written, plus `## Map` (the parts
  and "to change X, open Y", build/test/run commands, traps that bite).
- **Nested `AGENTS.md` in each folder with a role of its own:** its job, public entry
  points, test command, import boundaries, traps (reference README rather than duplicating).
- Short (~30 lines per folder, one screen for the root map). No plans, milestones, or
  decision history.

## `.agent/archive/` and `.agent/README.md`

Finished milestone files (with accepted reviews) and archived conversions live in
`.agent/archive/`; read only when history is needed.

`.agent/README.md`:

```markdown
Working files for milestone-flow. You don't need to read them:
ROADMAP.md, INBOX.md and REVIEW.md are your side.
```

## Commits

If the project is a Git repository:

- Standalone doc operations outside an active milestone branch (`inbox`, `roadmap`,
  `notes`, `think`, `gate` replies on `main`) commit as `docs(roadmap): …`,
  `docs(inbox): …`, `docs(notes): …`, `docs(brief): …`, `docs(review): …`, or
  `docs(map): …`.
- On an active milestone branch (`feat/<slug>`), drop standalone ceremony commits
  (`start M<n>`, `plan checks`, `mark build steps complete`, standalone `docs(map)`).
  Keep `Status: active`, `Now`, `## Checks`, and Plan ticks in the working tree so they
  land in meaningful checkpoint commits (working implementation + tests, review fixes if
  any, and Finish/review), then **squash-merge** the branch into `main` as one clean
  commit per milestone (`git checkout main && git merge --squash <branch> && git commit -m
  "<type>(<scope>): <summary>" && git branch -D <branch>`).

A separate worktree session hands its branch off with the trailer `Ready-to-land: M<n>`
on the branch's last commit so the main checkout can squash-merge it.
