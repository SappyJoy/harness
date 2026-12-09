---
name: think
description: Think a problem through with the user before any code or plan. Interviews them one question at a time, delegates parallel research (`think-context`, `think-research`) meanwhile, and writes a brief with assumptions, rival explanations, and rejected options; a hard choice gets a local page.
---

# Think first

Read the [layout reference](../../references/layout.md) and the relevant project files
unless they are already in context.

This needs the user, so it runs only in the main session, never in `milestone-runner`.
A runner that meets an open `UNKNOWN` from a brief puts it under **Waiting on you**; it
never invents the answer.

The aim is the user's own understanding, not a spec. Questions are neutral, the user's
guess comes before yours, and nothing here sounds more sure than the evidence. Begin
authorized implementation only after the research, interview, brief, and roadmap steps
are complete — even when the original request includes implementation.

While a `milestone-runner` works in this checkout, interview and research as usual, but
write and commit the brief only after it reports.

## 1. Draft what a plan needs

1. Start `think-context` for prior decisions and project evidence, and `think-research`
   for external options or feasibility, in parallel. Give each a distinct, bounded
   question; add another `think-research` agent for each independent open question when
   warranted, and tell the user what they are checking. If delegation is unavailable,
   report it and do the research directly. Meanwhile search `.agent/archive/` and
   `.agent/decisions.md` in the working tree for key words; what earlier milestones
   learned (dead ends, numbers) goes into the brief's **Checked**, with the milestone id,
   and fills slots the interview would otherwise ask.
2. From the problem and context, list what a plan needs, one line each, with `UNKNOWN`
   where nothing known fills it: the target, the unit, the metric and the bar it must
   pass, who uses the result, the constraints, what exists, and why now. Merge
   near-duplicates and rank the slots by what changes the plan most; the interview covers
   the top ones, and the rest stay `UNKNOWN` in the brief. Rival explanations and the
   pre-mortem are not slots: ask for them near the end.
3. **Data problem** (a dataset, labels, a model, a metric): add these slots:
   - how the sample was drawn, who labelled it, and how consistently;
   - whether dev and blind look like real input (not only like each other);
   - leakage between splits (near-duplicates, same user or source, time);
   - which decision the metric drives, and what a wrong answer costs;
   - checks Codex can run itself on a copy: feature drift against a deployment sample,
     labeller agreement, a split by group or time instead of at random.
4. Nothing `UNKNOWN`: say which constraints and success criteria you are using, skip the
   interview, and go straight to step 6 with the problem as it stands (no brief). Don't
   interview for show.

## 2. Interview

While the research agents work, interview the user one focused question at a time about
the slots that are `UNKNOWN`, the most decisive first.

- At most about ten questions, and every question offers "enough, go on". Say how many
  are left.
- Neutral questions: "How was this sample drawn?", not "Surely it was drawn at random?".
  Never state the user's view back to them as a fact. Ask "what would you expect to see
  if that were wrong?" rather than argue.
- For a judgment ("is dev like real input?"), the user's own guess and how sure they are
  (a percent) come first. Only then give your view and compare. Record both.
- Don't ask what files or research can answer. A judgment is still asked, guess first,
  even when a check will settle it; then the check runs and its result comes back as a
  question.
- When a research finding bears on a question, show it after the user has answered that
  question, with its source, never before.

## 3. Check meanwhile

Fold findings from `think-research` (web and the project's own data on a copy) into the
next questions and the brief. A finding that contradicts what the user said goes to them
as a question: "the sample shows X; how does that fit?". A check that can't be done stays
`UNKNOWN`; a fact a stated constraint depends on (for instance "free tier only") that
stays unverified is named as unverified in the brief.

## 4. A hard choice gets a page

When two or more options stay open after the interview and the user is less than about
80% sure of their lead (or the options differ on several counts), write a spec in
`.agent/think/<slug>.json` (format in the head of [page.py](page.py): `title`, `options`
with `name`, `for`, `against`, `assumes`, and `evidence`, plus `assumptions` with their
cheapest checks) and serve it in a persistent shell:

```sh
python3 <this skill dir>/page.py .agent/think/<slug>.json
```

Share its URL and ask the user to save (`.agent/think/<slug>.answers.md`) or paste the
copy-back block into chat. Read it, quote the choices in the brief, leave the file, and
stop the server with the `kill <PID>` line it printed (never `pkill -f`). Make the brief
usable as a normal Markdown file regardless. When one confirming question settles the
choice, ask that question instead.

## 5. The brief

In a new project (no source file yet), the local `brief_gate.py` hook refuses the first
source file written through `apply_patch` until `briefs/*.md` exists, so this brief is
what unblocks the code.

Write `briefs/<slug>.md`, about a screen (40 lines), in the user's words where you can,
distinguishing evidence from inference, with moved confidence shown as "60%, then 30%
after <finding>". Commit it with `.agent/think/` as `docs(brief): <slug>`:

```markdown
# <Problem in one line>

## Framing
<Target, unit, metric, the bar it must pass. `UNKNOWN` slots still open are listed here.>

## Assumptions
- <assumption> — sure: 70% — would change my mind: <what>

## Rival explanations
- <A> / <B>: <what each predicts, the cheapest check that tells them apart>

## How it could fail
- <two ways, a pre-mortem>

## Options
- **Chosen:** <option> — <why>
- Rejected: <option> — <why, in the user's words>

## Checked
<Findings of step 3 with source and date or command and number.>
```

Data problems add a `## Data` section with the facts of step 1.3. For a measured choice,
record expected outcome, metrics in priority order, and hard limits in
`.agent/decisions.md` when the user has given them. Keep the brief plain; no process
detail.

## 6. What it feeds

- Before a roadmap: use the [roadmap skill](../roadmap/SKILL.md) with the brief as the
  problem; each milestone's Goal links the brief.
- For one milestone: the link goes in its Goal; an open `UNKNOWN` the milestone needs
  becomes a `(you)` step in the Plan.
- No brief (step 1.4)? Nothing to link.
- Say what changed for the user in three lines, and what is still unknown.
