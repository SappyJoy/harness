#!/usr/bin/env python3
"""PreInvocation post-compaction invariant re-injection and runaway worker diagnostics.

Addresses The Compaction Cliff (`arXiv:2608.22752`, rule retention decaying to ~10%
after compaction) with zero warm-cache disruption:
- Incrementally tails `transcriptPath` from the last saved byte offset (<1 ms/turn).
- Emits concise role-appropriate behavioral invariants strictly ONCE per unique
  `{"type": "CHECKPOINT", "source": "SYSTEM"}` event (verified at 1-turn lag on
  `agy 1.5.22`, where append-only `injectSteps` preserves the warm post-compaction
  KV-cache prefix).
- Silently logs runaway step (`>150`) and prompt context (`>=400K`) crossings to a
  local JSONL diagnostics file without injecting anything into warm-cache turns.

Escape hatch: `MILESTONE_FLOW_COMPACTION_GUARD=off`.
"""

from __future__ import annotations

from collections.abc import Mapping
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import sys
import time
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import hook_utils  # noqa: E402

MODE_ENV = "MILESTONE_FLOW_COMPACTION_GUARD"
DIAG_LOG_ENV = "MILESTONE_FLOW_DIAGNOSTICS_LOG"

RUNAWAY_STEPS_THRESHOLD = 150
RUNAWAY_CONTEXT_THRESHOLD = 400_000
STATE_TTL_SECONDS = 14 * 24 * 3600

READONLY_SUBAGENTS = frozenset(
    {"milestone-reviewer", "milestone-evaluator", "research", "think-context", "think-research"}
)

ORCHESTRATOR_INVARIANTS = """\
Post-compaction invariants (milestone-flow orchestrator):
- Never edit code, test, config, or product files inline in main chat; delegate all code/milestone execution to a native `self` subagent via `invoke_subagent(TypeName="self", ...)`.
- Direct main-chat edits are allowed ONLY for workflow/map docs (`ROADMAP.md`, `INBOX.md`, `REVIEW.md`, `.agent/`, `briefs/`, `notes/`, `book/`, `AGENTS.md`).
- Never push, force-push, or rewrite git history without asking; never use raw shell `sleep`/`pgrep` polling loops."""

WORKER_INVARIANTS = """\
Post-compaction invariants (milestone-flow worker):
- Execute ONLY your assigned milestone; do not start the next milestone.
- Run full test suites via `suites.py` before Finish, run fresh-context `milestone-reviewer` before squash-merge (and `milestone-evaluator` at `🚦` gates), then squash-merge (`git merge --squash <branch>` + `git commit` + `git branch -D <branch>`).
- Never use raw `sleep`/`pgrep` polling loops (use `job_wait.py`, reactive wakeup, or `schedule`); test only on throwaway data (never mutate `~/.gemini/` or real user data); never push without asking.
- Return ONLY the standard runner report via `send_message` to your caller."""

READONLY_SUBAGENT_INVARIANTS = """\
Post-compaction invariants (read-only subagent):
- Strictly read-only: never edit or create project files, commit, or merge; run checks only on throwaway data (never mutate `~/.gemini/` or real user data).
- Report only verified evidence via `send_message` to your caller."""


def is_guard_enabled(env: Mapping[str, str] | None = None) -> bool:
    source = os.environ if env is None else env
    return source.get(MODE_ENV, "").strip().lower() not in ("off", "none", "0", "false")


def diagnostics_log_path(data_dir: Path, env: Mapping[str, str] | None = None) -> Path:
    source = os.environ if env is None else env
    explicit = source.get(DIAG_LOG_ENV, "").strip()
    if explicit:
        return Path(explicit).expanduser()
    return data_dir / "runaway-diagnostics.jsonl"


def _state_key(root: Path, conversation_id: str) -> str:
    return hashlib.sha1(f"{root.resolve()}\0{conversation_id}".encode()).hexdigest()[:16]


def state_path(data_dir: Path, root: Path, conversation_id: str) -> Path:
    return data_dir / "compaction-state" / f"{_state_key(root, conversation_id)}.json"


def _load_state(path: Path) -> dict[str, Any]:
    default: dict[str, Any] = {
        "offset": 0,
        "injected_checkpoints": [],
        "logged_runaway_steps": False,
        "logged_runaway_context": False,
        "last_step_index": 0,
        "last_prompt_tokens": 0,
        "peak_prompt_tokens": 0,
        "last_model": "",
    }
    if not path.is_file():
        return default
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default
    if not isinstance(data, dict):
        return default
    return {**default, **data}


def prune_state_files(data_dir: Path, now: float) -> None:
    folder = data_dir / "compaction-state"
    if not folder.is_dir():
        return
    for old in folder.glob("*.json"):
        try:
            if now - old.stat().st_mtime > STATE_TTL_SECONDS:
                old.unlink(missing_ok=True)
        except OSError:
            pass


def _append_diagnostic(log_path: Path, record: dict[str, Any]) -> None:
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _scan_transcript_delta(
    transcript_path: Path,
    offset: int,
) -> tuple[int, list[int], int, int, int, str]:
    """Read newly appended complete lines from `transcript_path` starting at `offset`.

    Returns `(new_offset, checkpoint_steps, max_step_index, latest_prompt_tokens, peak_prompt_tokens, latest_model)`.
    """
    try:
        size = transcript_path.stat().st_size
    except OSError:
        return offset, [], 0, 0, 0, ""
    if size == 0:
        return 0, [], 0, 0, 0, ""
    start = 0 if size < offset else offset
    if start == size:
        return size, [], 0, 0, 0, ""
    try:
        with transcript_path.open("rb") as fh:
            fh.seek(start)
            raw = fh.read()
    except OSError:
        return offset, [], 0, 0, 0, ""

    last_nl = raw.rfind(b"\n")
    if last_nl == -1:
        # Incomplete line; wait for newline on next invocation unless tiny file without trailing nl.
        complete = raw
        new_offset = start + len(raw)
        if not complete.strip().endswith(b"}"):
            return start, [], 0, 0, 0, ""
    else:
        complete = raw[: last_nl + 1]
        new_offset = start + last_nl + 1

    checkpoints: list[int] = []
    max_step = 0
    latest_tokens = 0
    peak_tokens = 0
    latest_model = ""

    for line in complete.decode("utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        si = obj.get("step_index")
        if isinstance(si, int) and si > max_step:
            max_step = si
        etype = obj.get("type")
        if etype == "CHECKPOINT":
            src = str(obj.get("source") or "")
            if src in ("SYSTEM", "USER", "USER_EXPLICIT", ""):
                cp_id = si if isinstance(si, int) else max_step
                checkpoints.append(cp_id)
        elif etype == "PLANNER_RESPONSE":
            used = int(obj.get("input_tokens") or 0) + int(obj.get("cache_read_tokens") or 0)
            if used > 0:
                latest_tokens = used
                if used > peak_tokens:
                    peak_tokens = used
                latest_model = str(obj.get("model") or latest_model)

    return new_offset, checkpoints, max_step, latest_tokens, peak_tokens, latest_model


def _invariants_for(event: Mapping[str, Any], env: Mapping[str, str]) -> str:
    if not hook_utils.is_subagent(event, env=env):
        return ORCHESTRATOR_INVARIANTS
    stype = hook_utils.subagent_type(event, env=env) or ""
    if stype in READONLY_SUBAGENTS:
        return READONLY_SUBAGENT_INVARIANTS
    return WORKER_INVARIANTS


def check_pre_invocation(
    event: Mapping[str, Any],
    root: Path,
    data_dir: Path,
    *,
    env: Mapping[str, str] | None = None,
) -> str | None:
    """Inspect transcript delta; log runaway crossings; return invariant text iff a new CHECKPOINT occurred."""
    source_env = os.environ if env is None else env
    if not is_guard_enabled(source_env) or not hook_utils.uses_method(root):
        return None
    tr_raw = str(event.get("transcriptPath") or "").strip()
    if not tr_raw:
        return None
    tr_path = Path(tr_raw)
    if not tr_path.is_file():
        return None

    conv_id = str(event.get("conversationId") or "").strip() or "unknown"
    s_path = state_path(data_dir, root, conv_id)
    state = _load_state(s_path)

    new_offset, checkpoints, max_step, latest_tokens, peak_tokens, latest_model = _scan_transcript_delta(
        tr_path, int(state.get("offset") or 0)
    )
    if new_offset == state.get("offset") and not checkpoints:
        return None

    state["offset"] = new_offset
    if max_step > int(state.get("last_step_index") or 0):
        state["last_step_index"] = max_step
    if latest_tokens > 0:
        state["last_prompt_tokens"] = latest_tokens
    if peak_tokens > int(state.get("peak_prompt_tokens") or 0):
        state["peak_prompt_tokens"] = peak_tokens
    if latest_model:
        state["last_model"] = latest_model

    is_sub = hook_utils.is_subagent(event, env=source_env)
    stype = hook_utils.subagent_type(event, env=source_env) if is_sub else None
    now_iso = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    log_path = diagnostics_log_path(data_dir, source_env)

    base_diag = {
        "ts": now_iso,
        "conversation_id": conv_id,
        "root_conversation_id": str(event.get("rootConversationId") or conv_id),
        "is_subagent": is_sub,
        "subagent_type": stype,
        "repo": str(root.resolve()),
        "step_index": int(state["last_step_index"]),
        "prompt_tokens": int(state["last_prompt_tokens"]),
        "model": str(state["last_model"]),
    }

    if int(state["last_step_index"]) > RUNAWAY_STEPS_THRESHOLD and not state.get("logged_runaway_steps"):
        state["logged_runaway_steps"] = True
        _append_diagnostic(log_path, {**base_diag, "kind": "runaway_steps", "checkpoint_step": None})

    peak_seen = max(int(state.get("peak_prompt_tokens") or 0), int(state["last_prompt_tokens"]))
    if peak_seen >= RUNAWAY_CONTEXT_THRESHOLD and not state.get("logged_runaway_context"):
        state["logged_runaway_context"] = True
        _append_diagnostic(
            log_path,
            {**base_diag, "prompt_tokens": peak_seen, "kind": "runaway_context", "checkpoint_step": None},
        )

    seen_cps = list(state.get("injected_checkpoints") or [])
    new_cps = [cp for cp in checkpoints if cp not in seen_cps]
    injected_text: str | None = None
    if new_cps:
        seen_cps.extend(new_cps)
        state["injected_checkpoints"] = seen_cps
        _append_diagnostic(
            log_path,
            {**base_diag, "kind": "post_compaction", "checkpoint_step": new_cps[-1]},
        )
        injected_text = _invariants_for(event, source_env)

    try:
        hook_utils.write_atomic(s_path, json.dumps(state, ensure_ascii=False))
    except OSError:
        pass
    return injected_text


def on_pre_invocation(
    event: Mapping[str, Any],
    root: Path,
    data_dir: Path,
    *,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any] | None:
    text = check_pre_invocation(event, root, data_dir, env=env)
    return hook_utils.inject(text) if text else None


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return 0
    if not isinstance(event, dict) or event.get("hookEventName") != "PreInvocation":
        return 0
    ws = event.get("workspacePaths") or []
    base = event.get("cwd") or (ws[0] if ws else ".")
    data_dir = Path(os.environ.get("PLUGIN_DATA") or Path.home() / ".cache" / "milestone-flow")
    output = on_pre_invocation(event, hook_utils.project_root(Path(base)), data_dir)
    if output is not None:
        json.dump(output, sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
