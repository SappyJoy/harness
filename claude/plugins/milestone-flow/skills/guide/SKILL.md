---
name: guide
description: Tell the user where a milestone-flow project stands and lead them to the next step, including how to use Claude Code for it. Use when the user asks what to do, what's next, where we are, for status or help; also when a project without ROADMAP.md should start using milestone-flow.
---

# Guide

The user wants to know where things stand and what to do next, without reading the
agent docs or remembering the workflow. Lead them one clear step at a time.

## 1. Read the state yourself

Don't ask the user for it.

- No ROADMAP.md: the project doesn't use milestone-flow yet. The next step is
  `/milestone-flow:roadmap <what you want to build>`. Offer to help write that
  description, then stop here.
- Otherwise load the layout contract with the `milestone-flow:layout` skill, unless
  it's already in this conversation, and read: ROADMAP.md; REVIEW.md if it exists;
  INBOX.md, and `git diff HEAD -- INBOX.md` for notes not yet committed; the active
  milestone file in `.agent/milestones/`; `git status` and the current branch.

## 2. Find the one next step

Take the first that applies:

1. **The user's message replies to a review in REVIEW.md** (`go`, `ok`, `M<n> ok`,
   `later`, comments, or answers written into REVIEW.md): a plain `go` accepts. Use the
   `milestone-flow:gate` skill now instead of describing the step.
2. **Uncommitted changes other than INBOX.md and REVIEW.md:** ask the user what they
   are before anything else.
3. **A line under Waiting on you says Claude waits for it, or Next isn't empty and
   every milestone in it waits for a review:** that step, with the exact commands or words. For a review, the one that frees the most milestones (the
   table at the top of REVIEW.md, if there is one): the first thing to try from its Try
   it section, then its questions. The user replies `M<n> ok` with any comments, `go`
   for every review, or says what to change (a fix milestone).
4. **A milestone is active or planned that doesn't wait for a review:** the step is
   Claude's, even with reviews and lines under Waiting on you that Claude doesn't wait
   for. If the user said "go ahead" or "go", start it now with the
   `milestone-flow:milestone` skill instead of describing it. Otherwise the user's step
   is to say `go`.
5. **Next is empty:** suggest the Inbox ideas worth scheduling, and `/roadmap` to add
   them.

## 3. Reply

Ten lines at most, plus any text the user has to paste, in this order:

- **Where we are:** one or two sentences, from Now.
- **Next for you:** the step. Put commands or words to type in a code block. Never
  send the user into `.agent/`: if the step needs text from there (a prompt, a
  command), copy it into the reply.
- **Waiting on you:** the other lines from ROADMAP.md, if any, each review with what
  it holds back; Claude goes on without them.
- **Inbox:** how many notes, naming any that are new.
- **Tip:** one Claude Code habit from the list below that fits this moment. Don't
  repeat one within a session.

## Claude Code habits for this workflow

- A gate doesn't stop Claude: reply to a review when you have time. Data models and
  formats are Claude's choice, in the review's rulings. For an experiment, give a target
  once (what you expect, the metrics in order, the hard limits): Claude keeps the best
  option and the runner-up, and its review opens with a scoreboard of every round.
- Write to INBOX.md at any time, for example from nvim in a tmux split. Start a note
  with `!` if it's urgent. Or type `inbox: …` in the chat.
- In a project with `notes/`, `notes` opens the project's notes in the browser (link
  graph, backlinks, previews, search), and `<leader>p` finds and greps them in nvim.
  Each milestone's journal note says what it changed. "Write a note on …" asks for a
  new one; `/notes` seeds notes for a project that has none.
- A message typed while a milestone runs is passed on to the subagent building it;
  say "stop" to stop it. Esc only interrupts your own session.
- When Claude stops, `/clear` and then `go`: a fresh session continues from the files,
  and each reply costs less. Type `wrap` first: Claude writes what the session found
  into the repo and ends with `Safe to /clear.`
- `/context` shows what fills the context; `/compact` shrinks a long session.
- Shift+Tab switches modes: plan mode to talk without changes, auto mode to let Claude
  work alone.
- `claude --continue` reopens the last session in this folder; `/resume` picks an
  older one.
- The terminal notifies you when Claude stops and waits, so you can do other things
  meanwhile.
