---
name: book
description: Human-facing Project Book (`book/posts/NNN-<slug>.md`, `book/glossary.md`, `book/assets/`) for a milestone-flow repo. Seeds a repo's book, catches up missed milestones, updates on milestone Finish, and writes essays on demand in plain language (`ru`/`en`) with zero agent-process detail. Use for `/milestone-flow:book`, seeding or catching up a project book, writing a human-readable post or glossary entry, or at milestone Finish when `book/` exists.
argument-hint: "[seed | catch-up | topic]"
---

# Project Book

First load the layout contract with the `milestone-flow:layout` skill, unless it's
already in this conversation. Follow **The `book/` folder** and **Prose rules** below
so every post passes `check_book.py`.

Arguments: `$ARGUMENTS`

Pick the mode:

- **Update**: a milestone is about to finish (`milestone` skill Finish step, on the
  branch before squash-merge), in a project where `book/` (`book/posts/` or
  `book/glossary.md`) already exists.
- **Seed**: the repo has no `book/` yet (or no posts in `book/posts/`), and the user
  asked to opt it into a Project Book (`/milestone-flow:book seed` or "start a book").
- **Catch-up**: the repo already has `book/` (or a legacy HTML narrative book such as
  `docs/book/index.html`) that drifted behind archived milestones (for example,
  M10–M15), and the user asked to catch it up (`/milestone-flow:book catch-up`).
- **Write**: the user asks for a human-facing post on a specific topic or a glossary
  update (`/milestone-flow:book <topic>`).

Without `book/` and without the user asking for a book, write nothing: the Project Book
is opt-in per repo.

## The `book/` folder

Plain-Markdown essays and a living glossary that explain the project to its human owner
on GitHub, in a Markdown viewer, or in an editor — completely separated from internal
agent memory (`.agent/`).

```text
book/
  posts/
    001-<slug>.md       human-facing essay (3-digit zero-padded order prefix)
    002-<slug>.md
  assets/
    <name>.png          screenshots, charts, and diagrams referenced by posts/glossary
  glossary.md           optional living plain-language glossary of domain terms
```

### Post filenames and YAML frontmatter

- Place every post directly in `book/posts/` as `NNN-<slug>.md` (`001`, `002`, …,
  lowercase ASCII kebab-case slug, unique 3-digit prefix). Posts order newest first by
  `(date, NNN, stem)`.
- Open every post with standard YAML frontmatter using these exact 7 keys:

```yaml
---
title: "Why we split the narrative book from internal agent logs"
date: 2026-12-02
milestone: M25
summary: "How the human Project Book stays readable while agent checklists stay out of sight."
cover: book/assets/001-architecture.png
tags: [architecture, docs]
lang: en
---
```

- `title` (required): plain human essay title — never prefix with `M<n> 🚦`.
- `date` (required): ISO date `YYYY-MM-DD`.
- `milestone` (required for milestone/catch-up posts, optional for standalone topic
  essays): `M25`, `M28–M33`, or `[M28, M29]`.
- `summary` (required): 1–2 concise human sentences.
- `cover` (optional): repo-relative raster image path `book/assets/<name>.png` (must be
  a raster extension: `.png`, `.jpg`, `.jpeg`, `.webp`, `.gif`, `.avif` — **never** `.svg`).
- `tags` (required, non-empty): inline YAML list `[domain, architecture]` or block list.
- `lang` (required): `"ru"` or `"en"`, matching `book_lang` in `.agent/project.toml`
  when set (default `"en"` when unset).

### Images, diagrams, and links

- Use plain Markdown images — **never** Obsidian `![[...]]` embeds or links into
  `.agent/`.
- Inline body figures use relative `![Clear caption](../assets/<name>.png)` or
  repo-relative `![Clear caption](book/assets/<name>.png)`. Allowed body asset
  extensions: `.png`, `.jpg`, `.jpeg`, `.webp`, `.gif`, `.svg`, `.avif`, `.cast`.
- Copy useful screenshots from `.agent/review/M<n>/` into `book/assets/` under
  descriptive filenames rather than referencing `.agent/` directly.
- Standard Markdown tables and fenced ```` ```mermaid ```` blocks work natively in
  Markdown renderers (with a graceful code fallback offline). For custom visuals or
  screenshots, save `.svg` or `.png` files in `book/assets/` and embed them with
  `![Caption](../assets/<name>.svg)`.
- Put image captions in Markdown alt text (`![Caption](../assets/hero.png)`) without
  trailing `"title"` attributes inside `(...)`.

### Living glossary (`book/glossary.md`, optional)

Explain domain jargon, acronyms, metrics, and system concepts in plain language so the
owner can pick the project back up months later. `check_book.py` supports these exact
structures (at least one entry is required when the file exists):

- **Categorized H3 terms (recommended for rich explanations):**
  ```markdown
  # Glossary

  Short intro sentence on the domain vocabulary.

  ## Metrics

  ### Latency p90
  The 90th-percentile response time observed across requests…
  ```
- **Categorized bold bullets:**
  ```markdown
  ## Architecture

  - **Port ledger** — registry of fixed `10000–10100` app ports…
  ```
- **Flat H2 terms** (`## Term` followed by prose) or **flat bold bullets**
  (`- **Term** — definition`).

Update `book/glossary.md` in place whenever a milestone introduces or changes a domain
concept.

## Prose rules (human-only, zero agent-process detail)

Write strictly for the human owner reading on phone or desktop — not for another agent:

- **Language:** write every title, summary, body, and glossary entry strictly in the
  repo's `book_lang` (`"ru"` or `"en"` in `.agent/project.toml`).
- **Lead with *why*:** what real problem triggered the work and what changes for the
  owner now.
- **Explain simply:** build intuition before mechanics using plain analogies,
  step-by-step examples, and visual diagrams or screenshots.
- **Show concrete numbers:** latencies, counts, sizes, before/after measurements, costs,
  or error rates instead of vague claims ("faster", "cleaner").
- **Share trade-offs and surprises:** what alternatives were rejected and why, what
  failed on the first try, and what subtle edge cases actually mattered.
- **Zero agent-process detail:** NEVER put milestone-flow metadata, checklists, or
  harness internals into `book/`. Specifically forbid:
  - metadata lines: `Status:`, `Branch:`, `After:`, `Wait-for:`, `Ceiling:`,
    `Ready-to-land:`
  - milestone/review headers: `## Checks`, `## Gate`, `## Plan`, `## Log`, `## Result`,
    `## Scoreboard`, `## When you reply`, `## Rulings you might overturn`
  - internal tooling/process tokens: `suites.py`, `check_notes.py`, `check_book.py`,
    `orchestrator_guard`, `inbox_watch.py`, `run_role.py`, `skill_queue.py`,
    `milestone-evaluator`, `milestone-reviewer`, `milestone-runner`, `invoke_subagent`,
    `(ruling)`, `(you)` checklists, or paths into `.agent/milestones/`,
    `.agent/archive/`, `.agent/review/`, `.agent/think/`.
  - Keep raw task logs and checklists in `.agent/`.

## Modes

### Update (milestone Finish)

Called from `milestone` Finish on the branch **before** squash-merge when `book/`
exists:

1. **Decide write vs skip:**
   - **Write a post** when the milestone delivered a user-facing feature, new UI/CLI or
     workflow, architectural shift, algorithm/model change, benchmark result, or anything
     that changes how the owner understands or uses the system.
   - **Skip** for tiny internal refactors, formatting/lint tweaks, test-only cleanups,
     or pure plumbing with no change to system behavior or mental model. Log
     `- <date>: book: skipped (<brief reason>)` in the milestone's `## Log` and stop.
2. Read the milestone's observable changes (`git diff --stat main...HEAD`, new docs,
   screenshots, measured numbers) and existing posts in `book/posts/` to match voice and
   find the next 3-digit prefix (`max existing NNN + 1`, zero-padded).
3. Write `book/posts/NNN-<slug>.md` in the repo's `book_lang` (from
   `.agent/project.toml`), set `milestone: M<n>`, copy any helpful visuals into
   `book/assets/`, and update `book/glossary.md` if new domain terms appeared.
4. Run **Check** below (`check_book.py`) and fix every problem.
5. Leave the `book/` edits uncommitted on the branch so they fold cleanly into the
   Finish commit before squash-merge.

### Seed

Opt a repo into `book/`:

1. Determine `book_lang` (`"ru"` or `"en"` — check `.agent/project.toml` or existing
   repo docs; ask only if genuinely ambiguous) and ensure `.agent/project.toml` records
   `book_lang = "<lang>"`.
2. Read `README.md`, `docs/`, `ROADMAP.md`, `.agent/decisions.md`, and recent
   `.agent/archive/M*.md` to understand the domain, architecture, and completed work.
3. Create `book/posts/` and author 1–3 starter essays (`001-...`, `002-...`) explaining
   what the project is, why it exists, and how the core system works, tagging
   `milestone:` with the covered archived milestones.
4. Create `book/glossary.md` if the domain uses non-obvious terms or acronyms, and copy
   or generate clean diagrams/screenshots under `book/assets/`.
5. Run **Check** below, commit as `docs(book): seed project book`, and reply with post
   count and glossary entry count.

### Catch-up

Bring an existing `book/` (or a repo whose legacy HTML book drifted behind) up to date
across missed milestones:

1. Inspect `book/posts/*.md` (`milestone:` frontmatter) and any legacy narrative book to
   find the highest covered milestone, then list newer archived milestones in
   `.agent/archive/M*.md`.
2. Group missed milestones into 1–3 coherent thematic essays (skipping tiny internal
   refactors rather than writing mechanical 1:1 stubs). Set `milestone:` on each post
   to the exact range it covers (for example, `M10–M12`, `M13–M15`).
3. Write the posts in `book_lang`, update `book/glossary.md` for any newly introduced
   domain concepts, and place supporting figures in `book/assets/`.
4. Run **Check** below, commit as `docs(book): catch up M<first>–M<last>`, and reply
   with the new posts and covered milestone range.

### Write

Write an on-demand essay or glossary update requested by the user:

1. Read `.agent/project.toml` (`book_lang`) and existing `book/posts/` to pick the next
   `NNN-<slug>.md` (or update an existing post if the user asked to revise it).
2. Write the essay following the prose rules above (omit `milestone:` if it is a pure
   domain/architecture explainer not tied to a milestone, or set it when relevant);
   update `book/glossary.md` if requested or if new terms are introduced.
3. Run **Check** below, commit as `docs(book): <short topic>`, and reply with the post
   title.

## Check

Run the deterministic validator from this skill's base directory (the folder this file
is in):

```sh
python3 <base directory>/check_book.py
```

Pass a repo root or `book/` path as an optional argument (`check_book.py [PATH]`). It
validates post filenames (`NNN-<slug>.md`, no duplicate prefixes), YAML frontmatter,
`lang` alignment with `.agent/project.toml` `book_lang`, cover and inline asset paths,
`book/glossary.md` structure, `.agent/project.toml` schema/port range (`10000–10100`),
and agent-process leakage. Fix every reported error before committing.
