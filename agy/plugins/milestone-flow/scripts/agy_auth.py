#!/usr/bin/env python3
"""Validate `agy 1.5.22` file-store OAuth credentials, scrub headless env, and serialize refreshes.

With `~/.local/bin/agy` globally exporting `AGY_CLI_FORCE_FILE_TOKEN_STORAGE=true`,
all `agy` sessions share the `0600` file token store (`~/.gemini/antigravity-cli/antigravity-oauth-token`).
This module inspects and validates that store without ever printing or returning raw
tokens, secrets, or email addresses, tightens file permissions to `0600`, scrubs
parent-session `ANTIGRAVITY_*` RPC env vars for headless `agy -p` children, and
serializes expired-token refreshes across concurrent workers via `RefreshGate`.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping
import contextlib
import datetime as dt
import fcntl
import json
import os
from pathlib import Path
import re
import sys
import time
from typing import Any

TOKEN_FILE_ENV = "MILESTONE_FLOW_AGY_TOKEN_FILE"
SETTINGS_FILE_ENV = "MILESTONE_FLOW_AGY_SETTINGS"
AUTH_LOCK_ENV = "MILESTONE_FLOW_AGY_AUTH_LOCK"
REFRESH_LOCK_ENV = "MILESTONE_FLOW_AGY_REFRESH_LOCK"
AUTH_CHECK_ENV = "MILESTONE_FLOW_AGY_AUTH_CHECK"
STATE_DIR_ENV = "MILESTONE_FLOW_STATE_DIR"
FORCE_FILE_STORAGE_ENV = "AGY_CLI_FORCE_FILE_TOKEN_STORAGE"

NEAR_EXPIRY_SECONDS = 300.0
DEFAULT_LOCK_TIMEOUT = 5.0
DEFAULT_REFRESH_WAIT_TIMEOUT = 10.0
DEFAULT_REFRESH_HOLD_MAX = 8.0

PARENT_SESSION_SCRUB_VARS = (
    "ANTIGRAVITY_AGENT",
    "ANTIGRAVITY_CONVERSATION_ID",
    "ANTIGRAVITY_TRAJECTORY_ID",
    "ANTIGRAVITY_LS_ADDRESS",
    "ANTIGRAVITY_LS_VERSION",
    "ANTIGRAVITY_CSRF_TOKEN",
    "ANTIGRAVITY_SERVER_CSRF_TOKEN",
    "ANTIGRAVITY_CONTROL_IN",
    "ANTIGRAVITY_CONTROL_OUT",
    "ANTIGRAVITY_SOURCE_METADATA",
)

_TRUTHY = {"1", "true", "yes", "on"}
_FALSY = {"0", "false", "no", "off", "none"}
_RFC3339_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})(?:\.(\d+))?(Z|[+-]\d{2}:\d{2})$"
)


def _utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _iso_utc(ts: dt.datetime) -> str:
    return ts.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_rfc3339(value: Any) -> dt.datetime | None:
    """Parse RFC3339 timestamps (including Go 9-digit nanoseconds) or epoch numbers."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        ts = float(value) / 1000.0 if float(value) > 1e12 else float(value)
        return None if ts <= 0 else dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc)
    if not isinstance(value, str):
        raise ValueError("expiry must be an RFC3339 string or epoch number")
    text = value.strip()
    if not text:
        return None
    m = _RFC3339_RE.match(text)
    if not m:
        raise ValueError("malformed RFC3339 expiry timestamp")
    date_part, time_part, frac_part, tz_part = m.groups()
    if date_part.startswith("0001-01-01"):
        return None
    micro = (frac_part[:6].ljust(6, "0")) if frac_part else "000000"
    parsed = dt.datetime.fromisoformat(f"{date_part}T{time_part}.{micro}{'+00:00' if tz_part == 'Z' else tz_part}")
    return None if parsed.year <= 1970 else parsed.astimezone(dt.timezone.utc)


def default_home(env: Mapping[str, str] | None = None) -> Path:
    source_env = os.environ if env is None else env
    raw = source_env.get("HOME", "").strip()
    return Path(raw).expanduser() if raw else Path.home()


def state_dir_path(env: Mapping[str, str] | None = None) -> Path:
    source_env = os.environ if env is None else env
    override = source_env.get(STATE_DIR_ENV, "").strip()
    if override:
        return Path(override).expanduser()
    xdg = source_env.get("XDG_STATE_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else default_home(source_env) / ".local" / "state"
    return base / "agy-toolkit"


def resolve_token_file(explicit: str | Path | None = None, env: Mapping[str, str] | None = None) -> Path:
    if explicit is not None and str(explicit).strip():
        return Path(explicit).expanduser()
    source_env = os.environ if env is None else env
    override = source_env.get(TOKEN_FILE_ENV, "").strip()
    if override:
        return Path(override).expanduser()
    return default_home(source_env) / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"


def resolve_settings_file(explicit: str | Path | None = None, env: Mapping[str, str] | None = None) -> Path | None:
    if explicit is not None:
        raw = str(explicit).strip()
        return Path(raw).expanduser() if raw else None
    source_env = os.environ if env is None else env
    if SETTINGS_FILE_ENV in source_env:
        raw = source_env[SETTINGS_FILE_ENV].strip()
        return Path(raw).expanduser() if raw else None
    return default_home(source_env) / ".gemini" / "antigravity-cli" / "settings.json"


def resolve_lock_file(explicit: str | Path | None = None, env: Mapping[str, str] | None = None) -> Path:
    if explicit is not None and str(explicit).strip():
        return Path(explicit).expanduser()
    source_env = os.environ if env is None else env
    override = source_env.get(AUTH_LOCK_ENV, "").strip()
    return Path(override).expanduser() if override else state_dir_path(source_env) / "agy-auth.lock"


def resolve_refresh_lock_file(explicit: str | Path | None = None, env: Mapping[str, str] | None = None) -> Path:
    if explicit is not None and str(explicit).strip():
        return Path(explicit).expanduser()
    source_env = os.environ if env is None else env
    override = source_env.get(REFRESH_LOCK_ENV, "").strip()
    return Path(override).expanduser() if override else state_dir_path(source_env) / "agy-auth-refresh.lock"


def detect_alternate_auth(
    env: Mapping[str, str] | None = None,
    *,
    settings_file: str | Path | None = None,
) -> str | None:
    """Detect non-OAuth `agy` authentication modes (`AGY_ADC_AUTH`, gateway, or `GEMINI_API_KEY`)."""
    source_env = os.environ if env is None else env
    if source_env.get("AGY_ADC_AUTH", "").strip().lower() in _TRUTHY:
        return "adc"
    if source_env.get("AGY_LLM_GATEWAY_URL", "").strip() and source_env.get("AGY_LLM_GATEWAY_API_KEY", "").strip():
        return "gateway"
    if source_env.get("GEMINI_API_KEY", "").strip():
        sfile = resolve_settings_file(settings_file, env=source_env)
        if sfile is not None and sfile.is_file():
            try:
                cfg = json.loads(sfile.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                cfg = None
            if isinstance(cfg, dict) and str(cfg.get("modelProvider") or "").strip().lower() == "gemini":
                return "gemini_api_key"
    return None


def _empty_file_summary(state: str, *, present: bool = False, error: str | None = None) -> dict[str, Any]:
    return {
        "present": present,
        "state": state,
        "usable": False,
        "has_access_token": False,
        "has_refresh_token": False,
        "has_email": False,
        "auth_method": None,
        "token_type": None,
        "expiry": None,
        "seconds_remaining": None,
        "error": error,
    }


def _parse_stored_token(
    raw_text: str,
    *,
    now: dt.datetime | None = None,
    near_expiry_seconds: float = NEAR_EXPIRY_SECONDS,
) -> dict[str, Any]:
    now_utc = _utc_now() if now is None else now.astimezone(dt.timezone.utc)
    if not raw_text or not raw_text.strip():
        return _empty_file_summary("missing")
    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError:
        return _empty_file_summary("corrupt", present=True, error="invalid JSON in credential store")
    if not isinstance(data, dict) or not isinstance(data.get("token"), dict):
        return _empty_file_summary("corrupt", present=True, error="missing object field 'token' in StoredToken JSON")

    tok = data["token"]
    has_access = isinstance(tok.get("access_token"), str) and bool(tok["access_token"].strip())
    has_refresh = isinstance(tok.get("refresh_token"), str) and bool(tok["refresh_token"].strip())
    has_email = isinstance(data.get("id_token_email"), str) and bool(data["id_token_email"].strip())
    auth_method = str(data["auth_method"]).strip() if isinstance(data.get("auth_method"), str) else None
    token_type = str(tok["token_type"]).strip() if isinstance(tok.get("token_type"), str) else None

    raw_expiry = tok.get("expiry")
    if raw_expiry is None:
        raw_expiry = tok.get("expires_at", tok.get("expiry_date"))
    try:
        expiry_dt = parse_rfc3339(raw_expiry)
    except ValueError as exc:
        return {
            **_empty_file_summary("corrupt", present=True, error=str(exc)),
            "has_access_token": has_access,
            "has_refresh_token": has_refresh,
            "has_email": has_email,
            "auth_method": auth_method,
            "token_type": token_type,
        }

    remaining = (expiry_dt - now_utc).total_seconds() if expiry_dt is not None else None
    if not has_access and not has_refresh:
        state, usable, err = "missing_tokens", False, "credential contains neither access_token nor refresh_token"
    elif not has_access:
        state, usable, err = "expired_refreshable", True, None
    elif remaining is None:
        state, usable, err = "valid", True, None
    elif remaining <= 0:
        if has_refresh:
            state, usable, err = "expired_refreshable", True, None
        else:
            state, usable, err = "missing_refresh_token", False, "access_token expired and no refresh_token is stored"
    elif remaining <= near_expiry_seconds:
        state, usable, err = "near_expiry", True, None
    else:
        state, usable, err = "valid", True, None

    return {
        "present": True,
        "state": state,
        "usable": usable,
        "has_access_token": has_access,
        "has_refresh_token": has_refresh,
        "has_email": has_email,
        "auth_method": auth_method,
        "token_type": token_type,
        "expiry": _iso_utc(expiry_dt) if expiry_dt is not None else None,
        "seconds_remaining": round(remaining, 1) if remaining is not None else None,
        "error": err,
    }


def _inspect_file_store(token_file: Path, *, now: dt.datetime | None = None) -> dict[str, Any]:
    if not token_file.exists():
        summary = _empty_file_summary("missing")
        summary["path"] = str(token_file)
        summary["mode_octal"] = None
        return summary
    try:
        mode = oct(token_file.stat().st_mode & 0o777)
        raw = token_file.read_text(encoding="utf-8")
    except OSError as exc:
        summary = _empty_file_summary("unreadable", present=True, error=str(exc))
        summary["path"] = str(token_file)
        summary["mode_octal"] = None
        return summary
    summary = _parse_stored_token(raw, now=now)
    summary["path"] = str(token_file)
    summary["mode_octal"] = mode
    return summary


def write_token_file_atomic(path: Path, raw_json: str) -> None:
    """Write credential JSON atomically with strict `0600` permissions."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(raw_json)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise


def ensure_strict_permissions(path: Path) -> bool:
    """Ensure `path` has `0600` permissions; return True if permissions were tightened."""
    try:
        mode = path.stat().st_mode & 0o777
    except OSError:
        return False
    if mode != 0o600:
        os.chmod(path, 0o600)
        return True
    return False


@contextlib.contextmanager
def _exclusive_file_lock(lock_path: Path, timeout: float = DEFAULT_LOCK_TIMEOUT):
    lock_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(str(lock_path), os.O_RDWR | os.O_CREAT, 0o600)
    deadline = time.monotonic() + max(0.05, timeout)
    try:
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"timed out acquiring auth lock {lock_path}") from None
                time.sleep(0.03)
        yield
    finally:
        with contextlib.suppress(OSError):
            fcntl.flock(fd, fcntl.LOCK_UN)
        with contextlib.suppress(OSError):
            os.close(fd)


def _build_summary(
    file_summary: dict[str, Any],
    alternate_auth: str | None,
    *,
    actions: list[str] | None = None,
) -> dict[str, Any]:
    act = list(actions or [])
    if alternate_auth:
        return {
            "ok": True,
            "state": f"alternate_{alternate_auth}",
            "active_source": alternate_auth,
            "alternate_auth": alternate_auth,
            "actions": act,
            "diagnostic": f"Using alternate auth ({alternate_auth}); OAuth token file not required.",
            "file": file_summary,
        }
    fstate = file_summary["state"]
    if file_summary["usable"]:
        diag = f"OAuth token ready (source=file, state={fstate})."
        return {
            "ok": True,
            "state": fstate,
            "active_source": "file",
            "alternate_auth": None,
            "actions": act,
            "diagnostic": diag,
            "file": file_summary,
        }
    err = file_summary.get("error") or f"file store state={fstate}"
    return {
        "ok": False,
        "state": fstate,
        "active_source": "none",
        "alternate_auth": None,
        "actions": act,
        "diagnostic": f"{err}; run `agy login` to refresh ~/.gemini/antigravity-cli/antigravity-oauth-token.",
        "file": file_summary,
    }


def inspect_auth_state(
    *,
    token_file: str | Path | None = None,
    settings_file: str | Path | None = None,
    env: Mapping[str, str] | None = None,
    no_keyring: bool = True,  # kept for caller compatibility
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    """Read-only inspection of the OAuth file token store and alternate auth modes."""
    del no_keyring
    source_env = os.environ if env is None else env
    tfile = resolve_token_file(token_file, env=source_env)
    alt = detect_alternate_auth(source_env, settings_file=settings_file)
    return _build_summary(_inspect_file_store(tfile, now=now), alt)


def ensure_auth(
    *,
    token_file: str | Path | None = None,
    settings_file: str | Path | None = None,
    lock_file: str | Path | None = None,
    env: Mapping[str, str] | None = None,
    no_keyring: bool = True,  # kept for caller compatibility
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    """Validate the file token store and tighten permissions to `0600` under lock."""
    del no_keyring
    source_env = os.environ if env is None else env
    tfile = resolve_token_file(token_file, env=source_env)
    alt = detect_alternate_auth(source_env, settings_file=settings_file)
    actions: list[str] = []
    if tfile.exists():
        try:
            needs_chmod = (tfile.stat().st_mode & 0o777) != 0o600
        except OSError:
            needs_chmod = False
        if needs_chmod:
            lfile = resolve_lock_file(lock_file, env=source_env)
            with _exclusive_file_lock(lfile):
                if ensure_strict_permissions(tfile):
                    actions.append("tightened_file_permissions_0600")
    return _build_summary(_inspect_file_store(tfile, now=now), alt, actions=actions)


class RefreshGate:
    """Cross-process lock held briefly while an `agy -p` child refreshes an expired token file."""

    def __init__(
        self,
        fd: int,
        token_file: Path,
        initial_mtime_ns: int | None,
        *,
        max_hold_seconds: float = DEFAULT_REFRESH_HOLD_MAX,
    ) -> None:
        self._fd: int | None = fd
        self.token_file = token_file
        self.initial_mtime_ns = initial_mtime_ns
        self.max_hold_seconds = max_hold_seconds
        self.started_at = time.monotonic()

    @property
    def active(self) -> bool:
        return self._fd is not None

    def poll_release(self) -> bool:
        """Release early once `token_file` is refreshed (`state == 'valid'`) or `max_hold_seconds` elapses."""
        if self._fd is None:
            return True
        if time.monotonic() - self.started_at >= self.max_hold_seconds:
            self.release()
            return True
        try:
            cur_mtime = self.token_file.stat().st_mtime_ns
        except OSError:
            return False
        if cur_mtime != self.initial_mtime_ns and _inspect_file_store(self.token_file).get("state") == "valid":
            self.release()
            return True
        return False

    def release(self) -> None:
        if self._fd is None:
            return
        fd, self._fd = self._fd, None
        with contextlib.suppress(OSError):
            fcntl.flock(fd, fcntl.LOCK_UN)
        with contextlib.suppress(OSError):
            os.close(fd)


def acquire_refresh_gate(
    token_file: Path,
    lock_path: Path,
    *,
    wait_timeout: float = DEFAULT_REFRESH_WAIT_TIMEOUT,
    max_hold_seconds: float = DEFAULT_REFRESH_HOLD_MAX,
) -> tuple[RefreshGate | None, dict[str, Any] | None]:
    """Serialize concurrent `agy -p` launches when `token_file` is expired or near expiry."""
    lock_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(str(lock_path), os.O_RDWR | os.O_CREAT, 0o600)
    deadline = time.monotonic() + max(0.05, wait_timeout)
    acquired = waited = False
    try:
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except BlockingIOError:
                waited = True
                if time.monotonic() >= deadline:
                    os.close(fd)
                    return None, None
                time.sleep(0.04)

        rechecked = _inspect_file_store(token_file)
        if rechecked.get("state") == "valid":
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)
            rechecked["waited_for_peer_refresh"] = waited
            return None, rechecked

        try:
            mtime_ns: int | None = token_file.stat().st_mtime_ns
        except OSError:
            mtime_ns = None
        return RefreshGate(fd, token_file, mtime_ns, max_hold_seconds=max_hold_seconds), rechecked
    except BaseException:
        if acquired:
            with contextlib.suppress(OSError):
                fcntl.flock(fd, fcntl.LOCK_UN)
        with contextlib.suppress(OSError):
            os.close(fd)
        raise


def prepare_headless_env(
    base_env: Mapping[str, str],
    *,
    force_file_storage: bool = True,
) -> dict[str, str]:
    """Build a clean subprocess environment for headless `agy -p`."""
    child_env = {
        k: v
        for k, v in base_env.items()
        if k not in PARENT_SESSION_SCRUB_VARS and not k.startswith("ANTIGRAVITY_")
    }
    if force_file_storage:
        child_env[FORCE_FILE_STORAGE_ENV] = "true"
    return child_env


def format_status_text(info: Mapping[str, Any]) -> str:
    f = info["file"]
    lines = [
        f"ok: {info['ok']} (state: {info['state']}, source: {info['active_source']})",
        f"file: {f['state']} (present={f['present']}, refresh={f['has_refresh_token']}, "
        f"expiry={f['expiry'] or 'none'}, mode={f['mode_octal'] or 'none'}) [{f['path']}]",
    ]
    if info.get("actions"):
        lines.append(f"actions: {', '.join(info['actions'])}")
    lines.append(f"diagnostic: {info['diagnostic']}")
    return "\n".join(lines)


def _add_common_flags(parser: argparse.ArgumentParser, *, suppress: bool = False) -> None:
    def kw(base: dict[str, Any]) -> dict[str, Any]:
        return {**base, "default": argparse.SUPPRESS} if suppress else base

    parser.add_argument("--json", dest="as_json", **kw({"action": "store_true", "help": "Emit JSON output"}))
    parser.add_argument("--token-file", **kw({"default": None, "help": "Override antigravity-oauth-token path"}))
    parser.add_argument("--settings-file", **kw({"default": None, "help": "Override agy settings.json path"}))
    parser.add_argument("--lock-file", **kw({"default": None, "help": "Override agy-auth.lock path"}))
    parser.add_argument("--no-keyring", **kw({"action": "store_true", "help": "No-op (file-only store on agy 1.5.22)"}))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Inspect and validate the agy OAuth file token store.")
    _add_common_flags(parser)
    sub = parser.add_subparsers(dest="command")
    for name, help_text in (
        ("status", "Inspect OAuth file token store without modifying it"),
        ("ensure", "Validate file token store and ensure strict 0600 permissions"),
    ):
        _add_common_flags(sub.add_parser(name, help=help_text), suppress=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    cmd = args.command or "status"
    try:
        if cmd == "ensure":
            info = ensure_auth(
                token_file=args.token_file,
                settings_file=args.settings_file,
                lock_file=args.lock_file,
            )
        else:
            info = inspect_auth_state(token_file=args.token_file, settings_file=args.settings_file)
    except (OSError, TimeoutError) as exc:
        print(f"agy_auth: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(info, indent=2) if args.as_json else format_status_text(info))
    return 0 if info["ok"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
