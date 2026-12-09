---
name: wrap
description: Before starting a fresh session, write durable findings from this session into their proper project files (and stage cross-repo skill lessons via skill_queue.py), commit, and report Safe to /clear. Use when the user says "wrap" or "wrap up".
---

# Wrap

The user is about to clear or close this session. Make sure nothing durable is lost,
cheaply: read only the workflow files below, never the source tree.

1. **Active runner still working:** if a delegated `milestone-runner` has not reported
   back yet, leave its milestone, branch, and Log alone. Write any new notes to `INBOX.md`
   uncommitted (for it to sort later) and end with
   `Not safe to clear yet: the M<n> runner still works.` instead of step 5's line.
2. **Collect findings** from this session (since the last `wrap`, if any) that a fresh
   session would need and files do not yet hold:
   - a user decision → `.agent/decisions.md` (edited in place);
   - an idea, future question, or parked note → `INBOX.md`;
   - future work → a milestone in `Next`, or the active milestone's `Plan` / `Log`;
   - how something works (diagnosis, research) → opt-in `notes/` when `notes/index.md`
     exists, else the relevant milestone `Log`, else `INBOX.md`;
   - durable repo conventions or maps → `AGENTS.md`;
   - a durable cross-repo lesson belonging in an installed skill or rule (recurring
     pitfall, verification pattern, workflow failure, or device/SDK/tool fact) when
     working **outside** `codex/toolkit` → stage it via
     [skill_queue.py](../../scripts/skill_queue.py):
     `python3 <plugin_root>/scripts/skill_queue.py append --skill <name> --kind <pitfall|verification|workflow|fact> --label <measured|decompiled|inferred|open> --fact "<lesson>" --check "<verifiable check>" --evidence "<where>"`.
     Never edit `codex/toolkit` branches directly from another repository.

   Exclude what is already recorded, what commits already show, dropped ideas, and small
   talk.
3. **Deduplicate:** search `.agent/`, `INBOX.md`, `ROADMAP.md`, and `notes/` (if present),
   and check `git status` — skip anything already captured. Before staging cross-repo
   skill lessons, check `python3 <plugin_root>/scripts/skill_queue.py list --status all`
   so queued or promoted entries are not duplicated.
4. **Write & commit** each item following its owning skill (`layout`, `inbox` +
   [inbox_cap.py](../../scripts/inbox_cap.py), `notes`, or `skill_queue.py append` which
   writes outside the repo to `~/.local/state/codex-toolkit/skill-queue.jsonl`). Verify
   any active milestone has an accurate status and concrete next step. Commit workflow doc
   changes on the current branch preserving unrelated user changes.
5. **Reply:** one line per item written and where it went; one line naming any unrelated
   uncommitted changes left untouched (if any); then a final line `Safe to /clear.` (if
   nothing needed writing: no commit, reply `Nothing left to write. Safe to /clear.`).
