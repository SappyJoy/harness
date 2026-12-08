---
name: think
description: Think a problem through with the user before any code or plan. Interviews them one question at a time, checks the unknowns by research meanwhile, and writes a brief with their assumptions, rival explanations and the options they rejected; a hard choice gets a local page. Use for `/milestone-flow:think <problem>`, when the user says they want to think first or doubts their data or approach, and when the roadmap skill finds the problem unclear.
argument-hint: "<problem>"
---

# Think first

First load the layout contract with the `milestone-flow:layout` skill, unless it's
already in this conversation. Problem: $ARGUMENTS

This needs the user, so it runs only in the main session, never in a worker. A worker
that meets an open question from a brief puts it under Waiting on you; it never invents
the answer.

The aim is the user's own understanding, not a spec. Questions are neutral, the user's
guess comes before yours, and nothing here sounds more sure than the evidence.

While a worker works in this checkout, interview and research as usual, but write and
commit the brief only after it reports: the main session changes nothing in the tree meanwhile.

In **both** routing profiles (`smart` default and `cost`; see [model_profile.py](../../scripts/model_profile.py)),
the orchestrator runs on **Gemini 4 Neon (XHigh)** (`gemini-4-neon-xhigh`), and both
`think-context` and `think-research` run natively via
`invoke_subagent(..., Model="inherit")` on **Gemini 4 Neon (XHigh)**.

## 1. Draft what a plan needs

1. Start `think-context` natively via
   `invoke_subagent(TypeName="think-context", Role="Problem Context Scanner", Model="inherit", Prompt="<problem and where to look>")`.
   It describes what exists and what the files don't say. Meanwhile search `.agent/archive/`
   and `.agent/decisions.md` (`read_file` / `rg`, files in the working tree) for the
   problem's key words; what earlier milestones learned (dead ends, numbers) goes to the
   brief's Checked, with the milestone id, and fills slots the interview would ask.
2. From its report and the problem, list what a plan needs, one line each, with
   `UNKNOWN` where nothing known fills it: the target, the unit, the metric and the bar
   it must pass, who uses the result, the constraints, what exists, and why now.
   Merge near-duplicates and rank the slots by what changes the plan most; the
   interview covers the top ones, the rest stay `UNKNOWN` in the brief. Rival
   explanations and the pre-mortem are not slots: ask for them near the end.
3. **Data problem** (a dataset, labels, a model, a metric): add these slots.
   - how the sample was drawn, who labelled it, how consistently;
   - whether dev and blind look like real input (not only like each other);
   - leakage between splits (near-duplicates, the same user or source, time);
   - which decision the metric drives, and what a wrong answer costs;
   - the checks the agent can run itself: feature drift against a deployment sample,
     labeller agreement, a split by group or time instead of at random. Run them on a
     copy, in step 3.
4. Nothing `UNKNOWN`: say so, skip the interview, and go straight to step 6 with the
   problem as it stands (no brief). Don't interview for show.

## 2. Interview

Ask with `ask_question`, one question at a time, about the slots that are `UNKNOWN`,
the most decisive first.

- At most about ten questions, and every question offers "enough, go on". Say how many
  are left. Past ten, answers get worse.
- Neutral questions: "How was this sample drawn?", not "Surely it was drawn at random?".
  Never state the user's view back to them as a fact. Ask "what would you expect to
  see if that were wrong?" rather than argue.
- For a judgment ("is dev like real input?"), the user's own guess and how sure they are
  (a percent) come first. Only then give your view and compare. Write down both.
- A question is yours to answer when the files or the web can: don't ask what step 3 can
  find. A judgment is still asked, guess first, even when a check will settle it; then
  the check runs and its result comes back as a question.
- When a finding from step 3 bears on a question, show it after the user has answered
  that question, with its source, never before.

## 3. Check meanwhile

While the user answers, start `think-research` workers in parallel natively via
`invoke_subagent(TypeName="think-research", Role="Question Researcher", Model="inherit", Prompt="<question, problem, project files>")`,
one per open slot a check can fill. Each checks the web (work from August 2026 on first)
and the project's own data (on a copy). Fold their findings into
the next questions and the brief. A finding that contradicts what the user said goes to
them as a question: "the sample shows X; how does that fit?". A check that can't be done
stays an `UNKNOWN`; a fact a stated constraint depends on (for instance "free tier
only") that stays unverified is named as unverified in the brief.

## 4. A hard choice gets a page

When two or more options stay open after the interview and the user would judge them
better side by side, write a spec in `.agent/think/<slug>.json` (format in the head of
`page.py`: options with for, against, assumes and evidence, and the assumptions with
their cheapest checks; when research shows that no option fixes the real problem, say
so in the question) and serve it:

```
python3 <this skill's folder>/page.py .agent/think/<slug>.json
```

Run it in the background; it listens on 0.0.0.0 at the first free port in 10000-10100 and
prints a URL for this machine and one by host name for another. The user opens it in a
browser (local page only). The page's copy-back block holds
the user's choice, why they reject the others, each assumption's confidence and what
would change their mind; "Save answers" writes it to `.agent/think/<slug>.answers.md`,
or the user pastes the block into the chat; ask them to say "saved" or paste, since
nothing tells you. Read it, quote the choices in the brief,
leave the file, and stop the server with the `kill <PID>` line it printed (never `pkill -f`). An assumption
shown as "not set" or a rejection without a reason goes into the brief as exactly that.
Build a page only when two or more options are still open and the user is less than
about 80% sure of their lead, or the options differ on several counts. When one
confirming question settles it, ask that question instead.

## 5. The brief

In a new project (no source file yet) the `brief_gate.py` hook refuses the agent's first source
file until `briefs/*.md` exists, so this brief is what unblocks the code.

Write `briefs/<slug>.md`, about a screen (40 lines), in the user's words where you can,
a confidence that moved shown as "60%, then 30% after <finding>". Commit it with
`.agent/think/` as `docs(brief): <slug>`:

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

Data problems add a `## Data` section with the facts of step 1.3, not repeating Framing or
Checked. Keep it plain; no
process detail. It stays after the milestones are done: it is the record of what was
rejected.

## 6. What it feeds

- Before a roadmap: go on with the `milestone-flow:roadmap` skill's Start with the brief as
  the problem; each milestone's Goal links the brief.
- For one milestone: the link goes in its Goal; an open `UNKNOWN` the milestone needs
  becomes a `(you)` step in the Plan.
- No brief (step 1.4)? Nothing to link.
- Say what changed for the user in three lines, and what is still unknown.
