#!/usr/bin/env python3
"""Post-compaction invariant re-injection and runaway diagnostics for Codex 0.172.0.

Verified against Codex CLI 0.172.0 live hook contracts:
- `PostCompact` fires for root and subagent compaction, but its output schema strictly
  forbids `hookSpecificOutput`/`additionalContext` (`additionalProperties: false`) and
  `systemMessage` is not injected into model input. On `PostCompact`, this hook records
  a diagnostic entry silently (exit 0, no stdout).
- Immediately after `PostCompact`, Codex 0.172.0 emits `SessionStart` with
  `source: "compact"`, whose `hookSpecificOutput.additionalContext` IS injected directly
  into the model's next turn as a developer message. Wired under `SessionStart` with
  `matcher: "^compact$"`, this hook re-injects concise milestone-flow behavioral
  invariants without disturbing warm-cache turns.
- `check_runaway()` is called from `inbox_watch.py` on `UserPromptSubmit` to
  incrementally tail Codex's rollout JSONL and silently log runaway step (`>150`) and
  prompt context (`>=400K`) crossings without injecting anything into warm turns.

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

HOOKS_DIR = Path(__file__).resolve().parent
if str(HOOKS_DIR) not in sys.path:
    sys.path.insert(0, str(HOOKS_DIR))

import hook_utils  # noqa: E402

MODE_ENV = "MILESTONE_FLOW_COMPACTION_GUARD"
DIAG_LOG_ENV = "MILESTONE_FLOW_DIAGNOSTICS_LOG"

RUNAWAY_STEPS_THRESHOLD = 150
RUNAWAY_CONTEXT_THRESHOLD = 400_000
STATE_TTL_SECONDS = 14 * 24 * 3600
COMPACT_DEDUPE_WINDOW_SECONDS = 10.0

ORCHESTRATOR_INVARIANTS = """\
Post-compaction invariants (milestone-flow orchestrator):
- Never edit code, test, config, or product files inline in the main session; delegate all implementation and rework to `milestone-runner`.
- Direct main-session edits are allowed ONLY for workflow/map docs (`ROADMAP.md`, `INBOX.md`, `REVIEW.md`, `.no-brief`, `.agent/`, `briefs/`, `notes/`, `AGENTS.md`).
- Run `milestone-reviewer` on every milestone (`main...<commit>` for non-gates, `<base>...<commit>` for `🚦` gates), run `milestone-evaluator` at `🚦` gates, verify full suites via `suites.py` before `git merge --squash`, and stack `REVIEW.md` + squash-merge immediately at gates.
- Never poll with raw shell `sleep`/`pgrep` loops (use `job_wait.py`); test only on throwaway data (never mutate `~/.codex/` or real user data); never push without asking."""


def is_guard_enabled(env: Mapping[str, str] | None = None) -> bool:
    source = os.environ if env is None else env
    return source.get(MODE_ENV, "").strip().lower() not in ("off", "none", "0", "false")


def diagnostics_log_path(data_dir: Path, env: Mapping[str, str] | None = None) -> Path:
    source = os.environ if env is None else env
    explicit = source.get(DIAG_LOG_ENV, "").strip()
    if explicit:
        return Path(explicit).expanduser()
    return data_dir / "runaway-diagnostics.jsonl"


def _state_key(root: Path, sid: str) -> str:
    return hashlib.sha1(f"{root.resolve()}\0{sid}".encode()).hexdigest()[:16]


def state_path(data_dir: Path, root: Path, sid: str) -> Path:
    return data_dir / "compaction-state" / f"{_state_key(root, sid)}.json"


def _load_state(path: Path) -> dict[str, Any]:
    default: dict[str, Any] = {
        "offset": 0,
        "step_count": 0,
        "last_prompt_tokens": 0,
        "peak_prompt_tokens": 0,
        "last_model": "",
        "logged_runaway_steps": False,
        "logged_runaway_context": False,
        "last_post_compact_ts": 0.0,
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


def _scan_rollout_delta(
    transcript_path: Path,
    offset: int,
) -> tuple[int, int, int, int, str]:
    """Read newly appended complete lines from a Codex rollout JSONL starting at `offset`.

    Returns `(new_offset, delta_steps, latest_input_tokens, peak_input_tokens, latest_model)`.
    """
    try:
        size = transcript_path.stat().st_size
    except OSError:
        return offset, 0, 0, 0, ""
    if size == 0:
        return 0, 0, 0, 0, ""
    start = 0 if size < offset else offset
    if start == size:
        return size, 0, 0, 0, ""
    try:
        with transcript_path.open("rb") as fh:
            fh.seek(start)
            raw = fh.read()
    except OSError:
        return offset, 0, 0, 0, ""

    last_nl = raw.rfind(b"\n")
    if last_nl == -1:
        complete = raw
        new_offset = start + len(raw)
        if not complete.strip().endswith(b"}"):
            return start, 0, 0, 0, ""
    else:
        complete = raw[: last_nl + 1]
        new_offset = start + last_nl + 1

    delta_steps = 0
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
        typ = obj.get("type")
        payload = obj.get("payload")
        if not isinstance(payload, dict):
            continue
        ptyp = payload.get("type")
        if typ == "response_item" and ptyp in ("function_call", "custom_tool_call"):
            delta_steps += 1
        elif typ == "event_msg" and ptyp == "token_count":
            info = payload.get("info")
            if isinstance(info, dict):
                usage = info.get("last_token_usage") or info.get("total_token_usage")
                if isinstance(usage, dict):
                    used = int(usage.get("input_tokens") or 0)
                    if used > 0:
                        latest_tokens = used
                        if used > peak_tokens:
                            peak_tokens = used
        elif typ == "event_msg" and ptyp == "thread_settings_applied":
            ts = payload.get("thread_settings")
            if isinstance(ts, dict) and ts.get("model"):
                latest_model = str(ts["model"])

    return new_offset, delta_steps, latest_tokens, peak_tokens, latest_model


def _update_rollout_state(
    event: Mapping[str, Any],
    root: Path,
    data_dir: Path,
    *,
    env: Mapping[str, str],
) -> tuple[Path, dict[str, Any]]:
    sid = hook_utils.session_id(event) or "unknown"
    agent_id = str(event.get("agent_id") or "").strip()
    state_id = f"{sid}:{agent_id}" if agent_id else sid
    s_path = state_path(data_dir, root, state_id)
    state = _load_state(s_path)

    tr_raw = str(event.get("transcript_path") or "").strip()
    if tr_raw:
        tr_path = Path(tr_raw)
        if tr_path.is_file():
            new_offset, d_steps, latest_tokens, peak_tokens, latest_model = _scan_rollout_delta(
                tr_path, int(state.get("offset") or 0)
            )
            if new_offset < int(state.get("offset") or 0):
                state["step_count"] = d_steps
            else:
                state["step_count"] = int(state.get("step_count") or 0) + d_steps
            state["offset"] = new_offset
            if latest_tokens > 0:
                state["last_prompt_tokens"] = latest_tokens
            if peak_tokens > int(state.get("peak_prompt_tokens") or 0):
                state["peak_prompt_tokens"] = peak_tokens
            if latest_model:
                state["last_model"] = latest_model
    if not state.get("last_model") and event.get("model"):
        state["last_model"] = str(event["model"])
    return s_path, state


def _base_diag(event: Mapping[str, Any], root: Path, state: Mapping[str, Any], env: Mapping[str, str]) -> dict[str, Any]:
    is_sub = hook_utils.is_subagent(event, env=env)
    return {
        "ts": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "session_id": hook_utils.session_id(event) or "unknown",
        "agent_id": str(event.get("agent_id") or "").strip() or None,
        "is_subagent": is_sub,
        "agent_type": hook_utils.subagent_type(event, env=env) if is_sub else None,
        "repo": str(root.resolve()),
        "step_count": int(state.get("step_count") or 0),
        "prompt_tokens": int(state.get("last_prompt_tokens") or 0),
        "model": str(state.get("last_model") or event.get("model") or ""),
    }


def check_runaway(
    event: Mapping[str, Any],
    root: Path,
    data_dir: Path,
    *,
    env: Mapping[str, str] | None = None,
) -> None:
    """Incrementally scan rollout delta and silently log runaway thresholds (never injects)."""
    source_env = os.environ if env is None else env
    if not is_guard_enabled(source_env) or not hook_utils.uses_method(root):
        return
    tr_raw = str(event.get("transcript_path") or "").strip()
    if not tr_raw or not Path(tr_raw).is_file():
        return

    s_path, state = _update_rollout_state(event, root, data_dir, env=source_env)
    log_path = diagnostics_log_path(data_dir, source_env)
    base = _base_diag(event, root, state, source_env)

    if int(state["step_count"]) > RUNAWAY_STEPS_THRESHOLD and not state.get("logged_runaway_steps"):
        state["logged_runaway_steps"] = True
        _append_diagnostic(log_path, {**base, "kind": "runaway_steps"})

    peak = max(int(state.get("peak_prompt_tokens") or 0), int(state.get("last_prompt_tokens") or 0))
    if peak >= RUNAWAY_CONTEXT_THRESHOLD and not state.get("logged_runaway_context"):
        state["logged_runaway_context"] = True
        _append_diagnostic(log_path, {**base, "prompt_tokens": peak, "kind": "runaway_context"})

    try:
        hook_utils.write_atomic(s_path, json.dumps(state, ensure_ascii=False))
    except OSError:
        pass


def handle(
    event: Mapping[str, Any],
    data_dir: Path,
    *,
    env: Mapping[str, str] | None = None,
    now: float | None = None,
) -> dict[str, Any] | None:
    source_env = os.environ if env is None else env
    if not is_guard_enabled(source_env):
        return None
    name = event.get("hook_event_name")
    if name not in ("SessionStart", "PostCompact"):
        return None
    if name == "SessionStart" and event.get("source") != "compact":
        return None

    cwd = Path(str(event.get("cwd") or os.getcwd())).resolve()
    root = hook_utils.find_project_root(cwd)
    if root is None:
        return None

    ts = time.time() if now is None else now
    s_path, state = _update_rollout_state(event, root, data_dir, env=source_env)
    log_path = diagnostics_log_path(data_dir, source_env)
    base = _base_diag(event, root, state, source_env)

    if name == "PostCompact":
        state["last_post_compact_ts"] = ts
        _append_diagnostic(
            log_path,
            {**base, "kind": "post_compaction", "trigger": str(event.get("trigger") or "")},
        )
        try:
            hook_utils.write_atomic(s_path, json.dumps(state, ensure_ascii=False))
        except OSError:
            pass
        # PostCompact schema forbids hookSpecificOutput; exit 0 silently.
        return None

    # SessionStart(source="compact"): log if PostCompact didn't just log it, and inject invariants.
    last_pc = float(state.get("last_post_compact_ts") or 0.0)
    if ts - last_pc > COMPACT_DEDUPE_WINDOW_SECONDS:
        state["last_post_compact_ts"] = ts
        _append_diagnostic(log_path, {**base, "kind": "post_compaction", "trigger": "session_start_compact"})
    try:
        hook_utils.write_atomic(s_path, json.dumps(state, ensure_ascii=False))
    except OSError:
        pass
    return hook_utils.additional_context("SessionStart", ORCHESTRATOR_INVARIANTS)


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return 0
    if not isinstance(event, dict):
        return 0
    data_dir = Path(os.environ.get("PLUGIN_DATA") or Path.home() / ".cache" / "codex-milestone-flow")
    output = handle(event, data_dir)
    if output is not None:
        json.dump(output, sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
