---
name: guide
description: Explain the current state and next step of a milestone-flow project when the user asks "what next", "where are we", or for help with the workflow.
---

# Guide

If the project has no `ROADMAP.md`, offer to start one from the user's goal. In a
project with a roadmap, read `ROADMAP.md`, `INBOX.md`, `REVIEW.md` if present, the
active milestone, and Git status. Read the [layout reference](../../references/layout.md)
when interpreting dependencies or editing files.

If the user's message answers a review, handle it with the gate skill. If the
user says `go`, proceed with the next unblocked milestone using the milestone
skill. Otherwise identify one next action: the next unblocked milestone for
Codex, or the specific user step when all remaining work depends on it. Do not
make a review wait block unrelated milestones. Mention other pending reviews
briefly, with what they hold back.

Reply in roughly ten lines: where the project stands, the next result or user
action, and the Inbox count. Include exact commands only when the user needs to
run them; handle routine setup yourself when authorized.
