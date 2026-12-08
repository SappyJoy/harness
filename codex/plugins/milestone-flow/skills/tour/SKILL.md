---
name: tour
description: Give an on-demand guided tour of one part of a project, using concrete source locations and small questions to build understanding.
---

# Guided tour

Use when the user asks to be walked through a part of a project. Read the
relevant source and current project notes. Choose six to ten stops that trace
one real path through the feature, from entry point to result. Spend roughly
twenty minutes if the user follows along.

At each stop, give a clickable `path:line` location, explain what that code
does in one or two sentences, suggest a concrete lookup or experiment in
their editor (for example, go to definition or find references), then ask one
question about what they just saw. Wait for their answer before moving to the
next stop. Correct misunderstandings with the actual source. Adapt the later
stops to what the user asks. If the user wants you to open the stop in Neovim,
the [opener](open_stop.py) takes `FILE LINE [SYMBOL]` and uses the `NVIM` server.

End with a compact map of the part and a link to any existing project note
that covers it. Add or update a note only if the user asks or this project
already keeps `notes/index.md`.
