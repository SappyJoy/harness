#!/usr/bin/env python3
"""Manage the persistent milestone-flow model routing profile (`smart` vs `cost`) and SessionStart hook.

CLI: `model_profile.py [get | set smart|cost | status [--model M] | hook]`
State file resolution: `explicit` > `$MILESTONE_FLOW_PROFILE_FILE` >
`$MILESTONE_FLOW_STATE_DIR/model-profile.json` >
`$XDG_STATE_HOME/agy-toolkit/model-profile.json` >
`~/.local/state/agy-toolkit/model-profile.json`.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping
import datetime as dt
import json
import os
from pathlib import Path
import re
import sys
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agy_auth  # noqa: E402
import hook_utils  # noqa: E402

PROFILE_ENV = "MILESTONE_FLOW_PROFILE"
PROFILE_FILE_ENV = "MILESTONE_FLOW_PROFILE_FILE"
STATE_DIR_ENV = "MILESTONE_FLOW_STATE_DIR"
DEFAULT_PROFILE = "smart"
VALID_PROFILES = ("smart", "cost")
EFFORT_SUFFIXES = ("low", "medium", "high", "xhigh", "max")

PROFILE_ALIASES: dict[str, str] = {
    "smart": "smart",
    "max": "smart",
    "max-power": "smart",
    "cost": "cost",
    "cost-efficient": "cost",
}

_NEON = {"model": "gemini-4-neon-xhigh", "effort": "xhigh", "display": "Gemini 4 Neon (XHigh)"}
_NEON_SELF = {"role": "self", **_NEON, "method": "invoke_subagent", "tier": "inherit"}
_NEON_THINK = {**_NEON, "method": "invoke_subagent", "tier": "inherit"}

PROFILES: dict[str, dict[str, Any]] = {
    "smart": {
        "name": "smart",
        "label": "smart / max-power",
        "orchestrator": dict(_NEON),
        "think": dict(_NEON_THINK),
        "executor": dict(_NEON_SELF),
        "hard_executor": dict(_NEON_SELF),
        "docs_executor": dict(_NEON_SELF),
        "fallback_tier": "inherit",
        "summary": 'Orchestrator: Neon XHigh, Think/Research: Neon XHigh (native, inherit), Executor: Neon XHigh (native self, inherit)',
    },
    "cost": {
        "name": "cost",
        "label": "cost-efficient",
        "orchestrator": dict(_NEON),
        "think": dict(_NEON_THINK),
        "executor": {
            "role": "self",
            "model": "gemini-4-hydrogen-xhigh",
            "effort": "xhigh",
            "display": "Gemini 4 Hydrogen (XHigh)",
            "method": "invoke_subagent",
            "tier": "pro",
        },
        "hard_executor": dict(_NEON_SELF),
        "docs_executor": {
            "role": "self",
            "model": "gemini-4-hydrogen-high",
            "effort": "high",
            "display": "Gemini 4 Hydrogen (High)",
            "method": "invoke_subagent",
            "tier": "flash",
        },
        "fallback_tier": "inherit",
        "summary": (
            "Orchestrator: Neon XHigh, Think/Research: Neon XHigh (native, inherit), "
            "Executor: Hydrogen XHigh (self, pro) / Neon XHigh (UI & hard, inherit) / Hydrogen High (docs, flash)"
        ),
    },
}


def utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def normalize_profile(raw: str) -> str:
    key = re.sub(r"[\s_]+", "-", str(raw or "").strip().lower())
    if key in PROFILE_ALIASES:
        return PROFILE_ALIASES[key]
    raise ValueError(f"Unknown model profile {raw!r}; expected 'smart' or 'cost'")


def normalize_model_id(raw: str | None, effort: str = "") -> str:
    text = str(raw or "").strip()
    if not text or text.lower() == "auto":
        return ""
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    if slug.startswith("model-"):
        slug = slug[len("model-") :]
    slug = slug.replace("-tiered-", "-")
    eff = re.sub(r"[^a-z0-9]+", "", str(effort or "").lower())
    if eff and not any(slug.endswith(f"-{s}") for s in EFFORT_SUFFIXES):
        slug = f"{slug}-{eff}"
    return slug


def profile_path(explicit: str | Path | None = None, env: Mapping[str, str] | None = None) -> Path:
    if explicit:
        return Path(explicit).expanduser()
    source_env = os.environ if env is None else env
    file_override = source_env.get(PROFILE_FILE_ENV, "").strip()
    if file_override:
        return Path(file_override).expanduser()
    return agy_auth.state_dir_path(source_env) / "model-profile.json"


def read_stored_profile(path: Path) -> tuple[str | None, str | None]:
    if not path.exists():
        return None, None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid model profile state file {path}: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("profile"), str) or not data["profile"].strip():
        raise ValueError(f"Invalid model profile state file {path}: missing 'profile'")
    updated_at = data.get("updated_at")
    return normalize_profile(data["profile"]), str(updated_at) if updated_at is not None else None


def save_profile(
    profile_name: str,
    *,
    state_file: str | Path | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    canonical = normalize_profile(profile_name)
    path = profile_path(state_file, env=env)
    hook_utils.write_atomic(path, json.dumps({"profile": canonical, "updated_at": utc_now_iso()}, indent=2) + "\n")
    return resolve_profile(state_file=path, env=env)


def resolve_profile(
    *,
    state_file: str | Path | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    source_env = os.environ if env is None else env
    path = profile_path(state_file, env=source_env)
    env_raw = source_env.get(PROFILE_ENV, "").strip()
    env_profile = normalize_profile(env_raw) if env_raw else None

    stored_profile: str | None = None
    updated_at: str | None = None
    storage_error: str | None = None
    try:
        stored_profile, updated_at = read_stored_profile(path)
    except ValueError as exc:
        if env_profile is None:
            raise
        storage_error = str(exc)

    if env_profile is not None:
        active, source = env_profile, "env"
    elif stored_profile is not None:
        active, source = stored_profile, "file"
    else:
        active, source = DEFAULT_PROFILE, "default"

    cfg = PROFILES[active]
    result: dict[str, Any] = {
        "profile": active,
        "label": cfg["label"],
        "source": source,
        "stored_profile": stored_profile,
        "updated_at": updated_at,
        "env_override": env_profile,
        "state_file": str(path),
        "orchestrator": dict(cfg["orchestrator"]),
        "think": dict(cfg["think"]),
        "executor": dict(cfg["executor"]),
        "hard_executor": dict(cfg["hard_executor"]),
        "docs_executor": dict(cfg["docs_executor"]),
        "fallback_tier": cfg["fallback_tier"],
        "summary": cfg["summary"],
    }
    if storage_error:
        result["storage_error"] = storage_error
    return result


def get_active_profile(*, state_file: str | Path | None = None, env: Mapping[str, str] | None = None) -> str:
    return str(resolve_profile(state_file=state_file, env=env)["profile"])


def check_orchestrator_match(profile_name: str, active_model: str | None, *, effort: str = "") -> dict[str, Any]:
    canonical = normalize_profile(profile_name)
    target = PROFILES[canonical]["orchestrator"]
    norm = normalize_model_id(active_model, effort=effort)
    other = "cost" if canonical == "smart" else "smart"
    return {
        "active_model": active_model or None,
        "normalized_model": norm or None,
        "target_model": target["model"],
        "target_display": target["display"],
        "matches": (norm == target["model"]) if norm else None,
        "other_profile": other,
        "switch_command": f"/model ({target['display']})",
    }


def _should_check_auth(source_env: Mapping[str, str], *, token_file: str | Path | None = None) -> bool:
    flag = source_env.get(agy_auth.AUTH_CHECK_ENV, "").strip().lower()
    if flag in ("0", "false", "no", "off", "none"):
        return False
    if flag in ("1", "true", "yes", "on") or token_file is not None or source_env.get(agy_auth.TOKEN_FILE_ENV, "").strip():
        return True
    # Keep isolated unit tests (MILESTONE_FLOW_STATE_DIR set without mock token file) hermetic.
    return not bool(source_env.get(STATE_DIR_ENV, "").strip())


def detect_orchestrator_model(
    event: Mapping[str, Any],
    transcript: Path | None,
    *,
    settings_path: str | Path | None = None,
    env: Mapping[str, str] | None = None,
) -> tuple[str, str]:
    raw_model = str(event.get("modelName") or "").strip()
    effort = str(event.get("modelEffort") or event.get("effort") or "").strip()
    if raw_model and raw_model.lower() != "auto":
        return raw_model, effort
    if transcript is not None and transcript.is_file():
        usage = hook_utils.latest_prompt_usage(transcript)
        if usage and usage[1]:
            return usage[1], effort
    sfile = agy_auth.resolve_settings_file(settings_path, env=env)
    if sfile is not None and sfile.is_file():
        try:
            data = json.loads(sfile.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            data = None
        if isinstance(data, dict) and isinstance(data.get("model"), str):
            val = data["model"].strip()
            if val and val.lower() != "auto":
                return val, effort
    return "", ""


def format_session_note(
    status: Mapping[str, Any],
    match_info: Mapping[str, Any] | None = None,
    config_warning: str | None = None,
    auth_info: Mapping[str, Any] | None = None,
) -> str:
    profile = status["profile"]
    other = "cost" if profile == "smart" else "smart"
    source_tag = " [env]" if status.get("source") == "env" else ""
    lines = [f'Routing profile: {profile}{source_tag} ({status["summary"]}; switch via "switch to {other} mode").']
    if config_warning:
        lines.append(config_warning)
    if match_info and match_info.get("matches") is False:
        lines.append(
            f"Warning: active orchestrator model is {match_info['active_model']}, which differs from '{profile}' "
            f"target {match_info['target_display']} ({match_info['target_model']}). Run `/model` to switch to "
            f"{match_info['target_display']} (required so native `self` subagents inherit Neon XHigh)."
        )
    if auth_info is not None and not auth_info.get("ok", True):
        lines.append(f"Warning: agy OAuth needs sign-in ({auth_info['diagnostic']})")
    return "\n".join(lines)


def on_session_start(
    event: Mapping[str, Any],
    root: Path,
    *,
    state_file: str | Path | None = None,
    env: Mapping[str, str] | None = None,
    settings_path: str | Path | None = None,
    token_file: str | Path | None = None,
) -> dict[str, Any] | None:
    """SessionStart hook: surface routing profile and read-only auth/model warnings in milestone-flow repos."""
    if event.get("hookEventName") and event.get("hookEventName") != "SessionStart":
        return None
    source_env = os.environ if env is None else env
    if hook_utils.is_subagent(event, env=source_env) or not hook_utils.uses_method(root):
        return None

    auth_info: dict[str, Any] | None = None
    if _should_check_auth(source_env, token_file=token_file):
        try:
            auth_info = agy_auth.inspect_auth_state(
                token_file=token_file, settings_file=settings_path, env=source_env
            )
        except OSError:
            auth_info = None

    config_warning: str | None = None
    try:
        status = resolve_profile(state_file=state_file, env=source_env)
    except ValueError as exc:
        config_warning = f"Warning: {exc}; defaulting to '{DEFAULT_PROFILE}'."
        cfg = PROFILES[DEFAULT_PROFILE]
        status = {
            "profile": cfg["name"],
            "label": cfg["label"],
            "source": "default",
            "summary": cfg["summary"],
        }

    raw_tr = str(event.get("transcriptPath") or "")
    transcript = Path(raw_tr) if raw_tr else None
    active_model, active_effort = detect_orchestrator_model(
        event, transcript, settings_path=settings_path, env=source_env
    )
    match_info = (
        check_orchestrator_match(status["profile"], active_model, effort=active_effort) if active_model else None
    )
    return hook_utils.inject(format_session_note(status, match_info, config_warning, auth_info=auth_info))


def format_status_text(status: Mapping[str, Any], match_info: Mapping[str, Any] | None = None) -> str:
    ex, th = status["executor"], status["think"]
    lines = [
        f"profile: {status['profile']} ({status['label']}) [source: {status['source']}]",
        f"orchestrator: {status['orchestrator']['display']} ({status['orchestrator']['model']})",
        f'think/research: {th["display"]} ({th["model"]}) via {th["method"]}(Model="{th["tier"]}")',
        f'executor: {ex["display"]} ({ex["model"]}) via {ex["method"]}(TypeName="{ex["role"]}", Model="{ex["tier"]}")',
    ]
    if status["profile"] == "cost":
        for label, key in (("hard/ui executor", "hard_executor"), ("docs executor", "docs_executor")):
            c = status[key]
            lines.append(
                f'{label}: {c["display"]} ({c["model"]}) via {c["method"]}(TypeName="{c["role"]}", Model="{c["tier"]}")'
            )
    lines.append(f"state file: {status['state_file']} (saved: {status['stored_profile'] or 'none'})")
    if status["env_override"]:
        lines.append(f"env override: {PROFILE_ENV}={status['env_override']}")
    if match_info and match_info["matches"] is False:
        lines.append(
            f"mismatch: active orchestrator {match_info['active_model']} ({match_info['normalized_model']}) "
            f"!= {match_info['target_display']} ({match_info['target_model']}); "
            f"run /model to switch to {match_info['target_display']}"
        )
    return "\n".join(lines)


def _run_hook() -> int:
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return 0
    if not isinstance(event, dict) or event.get("hookEventName") != "SessionStart":
        return 0
    ws = event.get("workspacePaths") or []
    base = event.get("cwd") or (ws[0] if ws else ".")
    try:
        output = on_session_start(event, hook_utils.project_root(Path(base)))
    except OSError as err:
        print(f"milestone-flow startup hook: {err}", file=sys.stderr)
        return 1
    if output is not None:
        json.dump(output, sys.stdout)
    return 0


def _add_common_flags(parser: argparse.ArgumentParser, *, suppress: bool = False) -> None:
    def kw(base: dict[str, Any]) -> dict[str, Any]:
        return {**base, "default": argparse.SUPPRESS} if suppress else base

    parser.add_argument("--json", dest="as_json", **kw({"action": "store_true", "help": "Emit JSON output"}))
    parser.add_argument("--state-file", **kw({"default": None, "help": "Override model-profile.json path"}))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Get, set, inspect, or run the SessionStart hook for milestone-flow model routing."
    )
    _add_common_flags(parser)
    sub = parser.add_subparsers(dest="command")
    _add_common_flags(sub.add_parser("get", help="Print the active routing profile name"), suppress=True)
    p_set = sub.add_parser("set", help="Persist the active routing profile ('smart' or 'cost')")
    p_set.add_argument("profile", help="Target profile: smart (max-power default) or cost (cost-efficient)")
    _add_common_flags(p_set, suppress=True)
    p_status = sub.add_parser("status", help="Show effective profile, targets, and state file")
    p_status.add_argument("--model", default="", help="Active orchestrator model to compare against profile")
    _add_common_flags(p_status, suppress=True)
    sub.add_parser("hook", help="Run as Antigravity SessionStart hook (reads JSON from stdin)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    cmd = args.command or "status"
    if cmd == "hook":
        return _run_hook()
    try:
        if cmd == "get":
            status = resolve_profile(state_file=args.state_file)
            print(json.dumps(status, indent=2) if args.as_json else status["profile"])
            return 0
        if cmd == "set":
            status = save_profile(args.profile, state_file=args.state_file)
            if args.as_json:
                print(json.dumps(status, indent=2))
            else:
                print(f"Model routing profile set to {status['profile']} ({status['label']}) [{status['state_file']}].")
                print(f"Targets: {status['summary']}.")
                print(
                    f"In interactive agy, run `/model` to verify/switch orchestrator to "
                    f"{status['orchestrator']['display']} ({status['orchestrator']['model']})."
                )
                if status["env_override"] and status["env_override"] != status["stored_profile"]:
                    print(
                        f"Note: {PROFILE_ENV}={status['env_override']} overrides the saved file in this shell.",
                        file=sys.stderr,
                    )
            return 0
        status = resolve_profile(state_file=args.state_file)
        active_model = getattr(args, "model", "")
        match_info = check_orchestrator_match(status["profile"], active_model) if active_model else None
        if args.as_json:
            out = {**status, **({"orchestrator_match": match_info} if match_info is not None else {})}
            print(json.dumps(out, indent=2))
        else:
            print(format_status_text(status, match_info))
        return 0
    except ValueError as exc:
        print(f"model_profile: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
