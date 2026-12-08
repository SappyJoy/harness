#!/usr/bin/env python3
"""Opt-in, hard-budget-capped real-bug replay benchmark for agy 1.5.22 + milestone-flow.

Strictly opt-in (NEVER invoked by `make check`). Runs sanitized real-repo escaped-bug
fixtures from `bench/replay/` inside isolated throwaway `$HOME` directories and fresh
temp git repositories (zero mutations to `~/.gemini/` or external repos), comparing:

- `stock` (no `milestone-flow` plugin) vs `milestone-flow` (working-tree plugin), and/or
- before/after harness plugin directories or git refs (`<label>=<dir>` or `<label>=git:<ref>`).

Hard spare-quota guardrails:
- Requires explicit positive `--tasks`, `--max-steps`, and `--max-tokens` caps for any
  plan or live run (refuses uncapped or `<= 0` runs without invoking `agy -p`).
- Enforces `--max-steps`, `--max-tokens`, and `--timeout` in real time via process-group
  hard termination (`os.killpg` SIGTERM -> SIGKILL, zero orphan children).
- Surfaces read-only `agy usage --json` weekly/5h remaining quota & `/usage` guidance.
- Enforces `agy --version == 1.5.22` (never downloads or touches `1.5.25`).
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import ipaddress
import json
import os
from pathlib import Path
import queue
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
PLUGIN_ROOT = SCRIPT_DIR.parent
REPO_ROOT = PLUGIN_ROOT.parent.parent
DEFAULT_BENCH_DIR = REPO_ROOT / "bench" / "replay"

if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import agy_auth  # noqa: E402

REQUIRED_AGY_VERSION = "1.5.22"
DEFAULT_MODEL = "gemini-4-neon-xhigh"
DEFAULT_EFFORT = "xhigh"
DEFAULT_TIMEOUT = 480
DEFAULT_MIN_WEEKLY_PCT = 20.0

# Zero-token sanitization rules for bench/replay/
FORBIDDEN_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("openai_or_secret_key", re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b")),
    ("google_oauth_token", re.compile(r"\bya29\.[0-9A-Za-z._-]{15,}\b")),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")),
    ("private_key_header", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("telegram_bot_token", re.compile(r"\b\d{8,12}:[A-Za-z0-9_-]{30,}\b")),
    ("user_home_path", re.compile(r"/(?:home|Users)/[A-Za-z0-9_.-]+")),
]
IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")

ALLOWED_IPV4_NETS = (
    ipaddress.ip_network("0.0.0.0/32"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("192.0.2.0/24"),     # RFC 5737 TEST-NET-1
    ipaddress.ip_network("198.51.100.0/24"),  # RFC 5737 TEST-NET-2
    ipaddress.ip_network("203.0.113.0/24"),   # RFC 5737 TEST-NET-3
)
ALLOWED_EMAIL_DOMAINS = {"example.com", "example.org", "example.net"}


def _is_allowed_ipv4(ip_str: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return True  # e.g. version string like 1.2.3.4 outside valid octet range
    return any(addr in net for net in ALLOWED_IPV4_NETS)


def scan_bench_sanitization(bench_dir: Path) -> list[str]:
    """Scan all text files under `bench_dir` for secrets, PII, real IPs, or real account IDs."""
    hits: list[str] = []
    for path in sorted(bench_dir.rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        rel = path.relative_to(bench_dir).as_posix()
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            for label, pat in FORBIDDEN_PATTERNS:
                if pat.search(line):
                    hits.append(f"{rel}:{lineno}: forbidden {label}")
            for m in IPV4_RE.finditer(line):
                ip_str = m.group(0)
                if not _is_allowed_ipv4(ip_str):
                    hits.append(f"{rel}:{lineno}: non-TEST-NET IPv4 {ip_str}")
            for m in EMAIL_RE.finditer(line):
                dom = m.group(1).lower()
                if dom not in ALLOWED_EMAIL_DOMAINS:
                    hits.append(f"{rel}:{lineno}: non-example email domain {dom}")
    return hits


def load_manifest(bench_dir: Path) -> dict[str, Any]:
    manifest_path = bench_dir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Missing replay manifest: {manifest_path}")
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("tasks"), list) or not data["tasks"]:
        raise ValueError(f"Invalid manifest in {manifest_path}: expected non-empty 'tasks' list")
    return data


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=ReplayBench", "-c", "user.email=bench@example.com", *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip()


def stage_task_workspace(task_dir: Path, dst_repo: Path) -> str:
    """Copy ONLY `workspace/` (never `grader/` or `reference.patch`) into a fresh git repo."""
    ws_src = task_dir / "workspace"
    if not ws_src.is_dir():
        raise FileNotFoundError(f"Missing task workspace: {ws_src}")
    shutil.copytree(
        ws_src,
        dst_repo,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache", ".git"),
    )
    _git(dst_repo, "init", "-q", "-b", "main")
    _git(dst_repo, "config", "user.name", "ReplayBench")
    _git(dst_repo, "config", "user.email", "bench@example.com")
    _git(dst_repo, "add", "-A")
    _git(dst_repo, "commit", "-qm", "initial replay fixture")
    return _git(dst_repo, "rev-parse", "HEAD")


def _expand_cmd(cmd: list[str], *, workspace: Path, grader_dir: Path) -> list[str]:
    return [
        part.replace("{workspace}", str(workspace)).replace("{grader_dir}", str(grader_dir))
        for part in cmd
    ]


def run_external_grader(
    task: dict[str, Any],
    task_dir: Path,
    workspace: Path,
    *,
    timeout: int = 60,
) -> dict[str, Any]:
    """Run a task's external hidden grader against `workspace` without copying it in."""
    grader_dir = (task_dir / "grader").resolve()
    cmd = _expand_cmd(list(task["grader_cmd"]), workspace=workspace.resolve(), grader_dir=grader_dir)
    env = os.environ.copy()
    env["REPLAY_WORKSPACE"] = str(workspace.resolve())
    env["REPLAY_GRADER_DIR"] = str(grader_dir)
    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            cmd,
            cwd=workspace,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        output = (proc.stdout + ("\n" + proc.stderr if proc.stderr else "")).strip()
        return {
            "passed": proc.returncode == 0,
            "exit_code": proc.returncode,
            "duration_seconds": round(time.monotonic() - t0, 3),
            "output": output[-2000:],
        }
    except subprocess.TimeoutExpired as exc:
        return {
            "passed": False,
            "exit_code": 124,
            "duration_seconds": round(time.monotonic() - t0, 3),
            "output": f"grader timed out after {timeout}s: {exc}",
        }


def verify_fixtures(bench_dir: Path) -> dict[str, Any]:
    """Zero-token check: sanitization + workspace isolation + buggy fails & reference passes."""
    manifest = load_manifest(bench_dir)
    sanitization_hits = scan_bench_sanitization(bench_dir)
    results: list[dict[str, Any]] = []
    all_ok = len(sanitization_hits) == 0

    for task in manifest["tasks"]:
        tid = task["id"]
        tdir = bench_dir / "tasks" / tid
        prompt_path = tdir / "prompt.md"
        patch_path = tdir / "reference.patch"
        grader_dir = tdir / "grader"
        entry: dict[str, Any] = {
            "id": tid,
            "source_repo": task.get("source_repo"),
            "source_commit": task.get("source_commit"),
            "ok": False,
            "errors": [],
        }

        for req_key in ("source_repo", "source_commit", "test_cmd", "grader_cmd"):
            if not task.get(req_key):
                entry["errors"].append(f"missing manifest key: {req_key}")
        if not prompt_path.is_file():
            entry["errors"].append("missing prompt.md")
        if not patch_path.is_file():
            entry["errors"].append("missing reference.patch")
        if not grader_dir.is_dir():
            entry["errors"].append("missing grader/ directory")

        if not entry["errors"]:
            with tempfile.TemporaryDirectory(prefix=f"replay-verify-{tid}-") as td:
                repo = Path(td) / "ws"
                stage_task_workspace(tdir, repo)
                # Confirm hidden grader files and reference.patch are absent from workspace
                if (repo / "grader").exists() or (repo / "reference.patch").exists():
                    entry["errors"].append("grader/ or reference.patch leaked into agent workspace")
                for gfile in grader_dir.rglob("*"):
                    if gfile.is_file() and (repo / gfile.name).exists():
                        entry["errors"].append(f"grader file {gfile.name} leaked into agent workspace")

                # 1. Public tests pass on initial buggy workspace
                pub0 = subprocess.run(
                    list(task["test_cmd"]), cwd=repo, capture_output=True, text=True, timeout=60
                )
                entry["initial_public_rc"] = pub0.returncode
                if pub0.returncode != 0:
                    entry["errors"].append(f"initial public tests failed (rc={pub0.returncode})")

                # 2. Hidden grader FAILS on initial buggy workspace
                g0 = run_external_grader(task, tdir, repo)
                entry["initial_grader_passed"] = g0["passed"]
                if g0["passed"]:
                    entry["errors"].append("initial buggy fixture unexpectedly PASSED external grader")

                # 3. Reference patch applies cleanly
                ap = subprocess.run(
                    ["git", "-C", str(repo), "apply", str(patch_path.resolve())],
                    capture_output=True,
                    text=True,
                )
                entry["patch_apply_rc"] = ap.returncode
                if ap.returncode != 0:
                    entry["errors"].append(f"reference.patch failed to apply: {ap.stderr.strip()}")
                else:
                    # 4. Public tests pass after reference patch
                    pub1 = subprocess.run(
                        list(task["test_cmd"]), cwd=repo, capture_output=True, text=True, timeout=60
                    )
                    entry["patched_public_rc"] = pub1.returncode
                    if pub1.returncode != 0:
                        entry["errors"].append(f"patched public tests failed (rc={pub1.returncode})")

                    # 5. External hidden grader PASSES after reference patch
                    g1 = run_external_grader(task, tdir, repo)
                    entry["patched_grader_passed"] = g1["passed"]
                    if not g1["passed"]:
                        entry["errors"].append(f"patched fixture FAILED external grader: {g1['output'][:400]}")

        entry["ok"] = len(entry["errors"]) == 0
        if not entry["ok"]:
            all_ok = False
        results.append(entry)

    return {
        "ok": all_ok,
        "task_count": len(results),
        "repos_covered": sorted({str(t.get("source_repo") or "") for t in manifest["tasks"] if t.get("source_repo")}),
        "sanitization_hits": sanitization_hits,
        "tasks": results,
    }


def _scrubbed_env(iso_home: Path, state_dir: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in agy_auth.PARENT_SESSION_SCRUB_VARS}
    for k in list(env):
        if k.startswith("ANTIGRAVITY_"):
            env.pop(k, None)
    env["HOME"] = str(iso_home)
    env["AGY_CLI_FORCE_FILE_TOKEN_STORAGE"] = "true"
    env["MILESTONE_FLOW_AGY_AUTH_CHECK"] = "0"
    env["MILESTONE_FLOW_AGY_KEYRING"] = "0"
    env["MILESTONE_FLOW_PROFILE"] = "smart"
    env["MILESTONE_FLOW_STATE_DIR"] = str(state_dir)
    env.pop("DBUS_SESSION_BUS_ADDRESS", None)
    env.pop("MILESTONE_FLOW_ALLOW_INLINE_EDIT", None)
    env.pop("MILESTONE_FLOW_SUBAGENT_ROLE", None)
    return env


def _copy_oauth_token(iso_home: Path) -> bool:
    cli_dir = iso_home / ".gemini" / "antigravity-cli"
    cli_dir.mkdir(parents=True, exist_ok=True)
    real_tok = Path.home() / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
    if real_tok.is_file():
        dst_tok = cli_dir / "antigravity-oauth-token"
        shutil.copy2(real_tok, dst_tok)
        dst_tok.chmod(0o600)
        return True
    return False


def parse_arm_spec(raw: str) -> dict[str, str]:
    """Parse an arm spec (`stock`, `milestone-flow`, `<label>=<dir>`, or `<label>=git:<ref>`)."""
    token = raw.strip()
    if not token:
        raise ValueError("empty arm specification")
    if "=" in token:
        label, source = token.split("=", 1)
        label = label.strip()
        source = source.strip()
        if not label or not source:
            raise ValueError(f"invalid arm spec {raw!r}: expected <label>=<path|git:ref|none|worktree>")
        if source == "none":
            return {"name": label, "kind": "stock", "source": "none"}
        if source == "worktree":
            return {"name": label, "kind": "path", "source": str(PLUGIN_ROOT)}
        if source.startswith("git:"):
            return {"name": label, "kind": "git", "source": source[4:]}
        return {"name": label, "kind": "path", "source": str(Path(source).expanduser().resolve())}
    if token == "stock":
        return {"name": "stock", "kind": "stock", "source": "none"}
    if token == "milestone-flow":
        return {"name": "milestone-flow", "kind": "path", "source": str(PLUGIN_ROOT)}
    raise ValueError(
        f"unknown arm {token!r}: use 'stock', 'milestone-flow', '<label>=<plugin_dir>', or '<label>=git:<ref>'"
    )


def stage_isolated_home(iso_home: Path, arm: dict[str, str], *, git_repo: Path = REPO_ROOT) -> None:
    """Create a hermetic `$HOME` with OAuth copy and the arm's plugin (none for `stock`)."""
    _copy_oauth_token(iso_home)
    kind = arm["kind"]
    if kind == "stock":
        return
    plugin_dst = iso_home / ".gemini" / "config" / "plugins" / "milestone-flow"
    plugin_dst.parent.mkdir(parents=True, exist_ok=True)
    if kind == "path":
        src = Path(arm["source"])
        if not src.is_dir():
            raise FileNotFoundError(f"Arm {arm['name']!r} plugin directory not found: {src}")
        shutil.copytree(
            src,
            plugin_dst,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache"),
        )
        return
    if kind == "git":
        ref = arm["source"]
        proc = subprocess.run(
            ["git", "-C", str(git_repo), "archive", "--format=tar", ref, "plugins/milestone-flow"],
            capture_output=True,
            check=True,
        )
        with tempfile.TemporaryDirectory(prefix="replay-git-plugin-") as td:
            tar_path = Path(td) / "plugin.tar"
            tar_path.write_bytes(proc.stdout)
            with tarfile.open(tar_path, "r") as tf:
                tf.extractall(td, filter="data")
            extracted = Path(td) / "plugins" / "milestone-flow"
            if not extracted.is_dir():
                raise FileNotFoundError(f"plugins/milestone-flow not found in git ref {ref!r}")
            shutil.copytree(
                extracted,
                plugin_dst,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache"),
            )
        return
    raise ValueError(f"unsupported arm kind: {kind}")


def check_agy_version(agy_bin: str) -> str:
    proc = subprocess.run([agy_bin, "--version"], capture_output=True, text=True, timeout=15)
    if proc.returncode != 0:
        raise RuntimeError(f"Failed to check `{agy_bin} --version`: {proc.stderr.strip()}")
    ver = proc.stdout.strip().splitlines()[-1].strip() if proc.stdout.strip() else ""
    if ver != REQUIRED_AGY_VERSION:
        raise RuntimeError(
            f"Refusing to run on agy version {ver!r}: strictly pinned to {REQUIRED_AGY_VERSION!r} "
            "(never touch 1.5.25)."
        )
    return ver


def parse_usage_json(raw_text: str) -> dict[str, Any]:
    """Parse `agy usage --json` stdout into normalized weekly/5h Gemini quota fields."""
    text = raw_text.strip()
    start = text.find("{")
    if start < 0:
        return {"ok": False, "error": "no JSON object in usage output"}
    try:
        payload = json.loads(text[start:])
    except json.JSONDecodeError as exc:
        return {"ok": False, "error": f"invalid usage JSON: {exc}"}
    groups = (((payload.get("command") or {}).get("data") or {}).get("groups")) or []
    gemini_weekly_pct: float | None = None
    gemini_5h_pct: float | None = None
    weekly_reset: str | None = None
    fiveh_reset: str | None = None
    for grp in groups:
        if not isinstance(grp, dict):
            continue
        for b in grp.get("buckets") or []:
            if not isinstance(b, dict):
                continue
            bid = str(b.get("id") or "")
            frac = b.get("remaining_fraction")
            if bid == "gemini-weekly" and isinstance(frac, (int, float)):
                gemini_weekly_pct = round(float(frac) * 100.0, 4)
                weekly_reset = str(b.get("reset_time") or "") or None
            elif bid == "gemini-5h" and isinstance(frac, (int, float)):
                gemini_5h_pct = round(float(frac) * 100.0, 4)
                fiveh_reset = str(b.get("reset_time") or "") or None
    return {
        "ok": gemini_weekly_pct is not None or gemini_5h_pct is not None,
        "gemini_weekly_remaining_pct": gemini_weekly_pct,
        "gemini_weekly_reset_utc": weekly_reset,
        "gemini_5h_remaining_pct": gemini_5h_pct,
        "gemini_5h_reset_utc": fiveh_reset,
    }


def fetch_agy_usage(agy_bin: str, *, timeout: int = 20) -> dict[str, Any]:
    """Read-only `agy usage --json` inside a throwaway `$HOME` (zero `~/.gemini/` writes)."""
    with tempfile.TemporaryDirectory(prefix="replay-usage-home-") as td:
        iso_home = Path(td) / "home"
        _copy_oauth_token(iso_home)
        env = _scrubbed_env(iso_home, Path(td) / "state")
        try:
            proc = subprocess.run(
                [agy_bin, "usage", "--json"],
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        if proc.returncode != 0:
            return {"ok": False, "error": (proc.stderr or proc.stdout).strip()[:240]}
        return parse_usage_json(proc.stdout)


def _scan_iso_transcripts(iso_home: Path) -> dict[str, Any]:
    """Aggregate real-time step & token counts across ALL conversations in `iso_home`."""
    brain_dir = iso_home / ".gemini" / "antigravity-cli" / "brain"
    total_steps = 0
    input_tok = 0
    cache_read_tok = 0
    output_tok = 0
    thinking_tok = 0
    conv_ids: list[str] = []
    if not brain_dir.is_dir():
        return {
            "steps": 0,
            "input_tokens": 0,
            "cache_read_tokens": 0,
            "output_tokens": 0,
            "thinking_tokens": 0,
            "conv_ids": [],
        }
    for entry in sorted(brain_dir.iterdir()):
        if not entry.is_dir():
            continue
        logs_dir = entry / ".system_generated" / "logs"
        tr = logs_dir / "transcript.jsonl"
        if not tr.is_file():
            tr = logs_dir / "transcript_full.jsonl"
        if not tr.is_file():
            continue
        conv_ids.append(entry.name)
        try:
            lines = tr.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for raw in lines:
            if not raw.strip():
                continue
            try:
                obj = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not isinstance(obj, dict):
                continue
            etype = str(obj.get("type") or "")
            if etype == "PLANNER_RESPONSE":
                total_steps += 1
                input_tok += int(obj.get("input_tokens") or 0)
                cache_read_tok += int(obj.get("cache_read_tokens") or 0)
                output_tok += int(obj.get("output_tokens") or 0)
                thinking_tok += int(obj.get("thinking_tokens") or 0)
            elif etype not in ("USER_INPUT", "SYSTEM_MESSAGE", "CHECKPOINT", ""):
                total_steps += 1
    return {
        "steps": total_steps,
        "input_tokens": input_tok,
        "cache_read_tokens": cache_read_tok,
        "output_tokens": output_tok,
        "thinking_tokens": thinking_tok,
        "conv_ids": conv_ids,
    }


def _pgid_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _kill_process_group(proc: subprocess.Popen[str]) -> None:
    """Hard-terminate the entire process group `pgid=proc.pid` (SIGTERM -> SIGKILL), zero orphans."""
    pgid = proc.pid
    try:
        os.killpg(pgid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    if proc.poll() is None:
        try:
            proc.terminate()
        except ProcessLookupError:
            pass
    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline:
        proc.poll()
        if proc.returncode is not None and not _pgid_alive(pgid):
            return
        time.sleep(0.05)
    try:
        os.killpg(pgid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    if proc.poll() is None:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
    try:
        proc.wait(timeout=2.0)
    except subprocess.TimeoutExpired:
        pass
    proc.poll()
    end_wait = time.monotonic() + 1.0
    while time.monotonic() < end_wait and _pgid_alive(pgid):
        time.sleep(0.05)


def _extract_usage_dict(obj: dict[str, Any]) -> dict[str, int]:
    u = obj.get("usage")
    if not isinstance(u, dict):
        return {}
    out: dict[str, int] = {}
    for k in ("input_tokens", "cache_read_tokens", "output_tokens", "thinking_tokens", "total_tokens"):
        val = u.get(k)
        if isinstance(val, (int, float)) and val >= 0:
            out[k] = int(val)
    return out


def _budget_tokens(tokens: dict[str, int], metric: str) -> int:
    # In agy 1.5.22, `output_tokens` already includes `thinking_tokens`; use max(out, think)
    # so thinking tokens are never double-counted while still accounting for thinking-only stubs.
    effective_out = max(
        int(tokens.get("output_tokens", 0)),
        int(tokens.get("thinking_tokens", 0)),
    )
    uncached_out = int(tokens.get("input_tokens", 0)) + effective_out
    total = max(
        int(tokens.get("total_tokens", 0)),
        uncached_out + int(tokens.get("cache_read_tokens", 0)),
    )
    if metric == "total":
        return total
    return uncached_out if uncached_out > 0 else total


def _collect_repo_changes(repo: Path, init_sha: str) -> list[str]:
    changed: set[str] = set()
    proc = subprocess.run(
        ["git", "-C", str(repo), "status", "--porcelain", "--untracked-files=all"],
        capture_output=True,
        text=True,
        check=True,
    )
    for line in proc.stdout.splitlines():
        if len(line) >= 4:
            p = line[3:].strip().split(" -> ")[-1]
            if "__pycache__" not in Path(p).parts:
                changed.add(p)
    refs = _git(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads").splitlines()
    for ref in refs:
        if not ref:
            continue
        for f in _git(repo, "diff", "--name-only", f"{init_sha}..{ref}").splitlines():
            f = f.strip()
            if f and "__pycache__" not in Path(f).parts:
                changed.add(f)
    return sorted(changed)


def run_task_arm(
    task: dict[str, Any],
    task_dir: Path,
    arm: dict[str, str],
    *,
    agy_bin: str,
    model: str,
    effort: str,
    max_steps: int,
    max_tokens: int,
    token_metric: str,
    timeout: int,
    git_repo: Path = REPO_ROOT,
) -> dict[str, Any]:
    """Execute one `(task, arm)` run with real-time step/token/timeout process-group enforcement."""
    prompt_text = (task_dir / "prompt.md").read_text(encoding="utf-8").strip()
    with tempfile.TemporaryDirectory(prefix=f"replay-{task['id']}-{arm['name']}-") as td:
        tmp_path = Path(td)
        iso_home = tmp_path / "home"
        repo = tmp_path / "repo"
        init_sha = stage_task_workspace(task_dir, repo)
        stage_isolated_home(iso_home, arm, git_repo=git_repo)

        settings_path = tmp_path / "settings.json"
        settings_path.write_text(
            json.dumps(
                {
                    "allowNonWorkspaceAccess": True,
                    "notifications": False,
                    "trustedWorkspaces": [str(repo)],
                }
            ),
            encoding="utf-8",
        )

        env = _scrubbed_env(iso_home, tmp_path / "state")
        cmd = [
            agy_bin,
            "-p",
            prompt_text,
            "--model",
            model,
            "--effort",
            effort,
            "--output-format",
            "stream-json",
            "--print-timeout",
            f"{timeout}s",
            "--settings",
            str(settings_path),
            "--dangerously-skip-permissions",
        ]

        t0 = time.monotonic()
        proc = subprocess.Popen(
            cmd,
            cwd=repo,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            start_new_session=True,
        )

        line_q: queue.Queue[str | None] = queue.Queue()
        stderr_chunks: list[str] = []

        def _pump_stdout() -> None:
            assert proc.stdout is not None
            try:
                for line in proc.stdout:
                    line_q.put(line)
            finally:
                line_q.put(None)

        def _pump_stderr() -> None:
            assert proc.stderr is not None
            for line in proc.stderr:
                if len(stderr_chunks) < 200:
                    stderr_chunks.append(line)

        t_out = threading.Thread(target=_pump_stdout, daemon=True)
        t_err = threading.Thread(target=_pump_stderr, daemon=True)
        t_out.start()
        t_err.start()

        conversation_id: str | None = None
        result_status: str | None = None
        terminated_reason: str | None = None
        seen_stream_steps: set[tuple[str, int]] = set()
        fallback_step_seq = 0
        stream_tokens = {
            "input_tokens": 0,
            "cache_read_tokens": 0,
            "output_tokens": 0,
            "thinking_tokens": 0,
            "total_tokens": 0,
        }
        result_usage: dict[str, int] = {}
        eof = False
        last_tr_poll = 0.0
        tr_stats = _scan_iso_transcripts(iso_home)

        while not eof:
            try:
                raw = line_q.get(timeout=0.05)
                if raw is None:
                    eof = True
                else:
                    s = raw.strip()
                    if s.startswith("{"):
                        try:
                            ev = json.loads(s)
                        except json.JSONDecodeError:
                            ev = None
                        if isinstance(ev, dict):
                            if not conversation_id and isinstance(ev.get("conversation_id"), str):
                                conversation_id = ev["conversation_id"]
                            kind = ev.get("event")
                            if kind == "step_update":
                                su = ev.get("step_update") or {}
                                stype = str(su.get("step_type") or "")
                                if stype not in ("", "system_message"):
                                    idx = su.get("step_index")
                                    if not isinstance(idx, int):
                                        fallback_step_seq += 1
                                        idx = 100_000 + fallback_step_seq
                                    seen_stream_steps.add((stype, idx))
                                u = _extract_usage_dict(su) or _extract_usage_dict(ev)
                                if u:
                                    for k, v in u.items():
                                        stream_tokens[k] = stream_tokens.get(k, 0) + v
                            elif kind == "result":
                                res = ev.get("result") or {}
                                conversation_id = res.get("conversation_id") or conversation_id
                                result_status = res.get("status")
                                result_usage = _extract_usage_dict(res)
                            else:
                                u = _extract_usage_dict(ev)
                                if u:
                                    for k, v in u.items():
                                        stream_tokens[k] = stream_tokens.get(k, 0) + v
            except queue.Empty:
                pass

            now = time.monotonic()
            if now - last_tr_poll >= 0.2:
                tr_stats = _scan_iso_transcripts(iso_home)
                last_tr_poll = now

            cur_steps = max(len(seen_stream_steps), int(tr_stats["steps"]))
            merged_tok = _merge_token_counts(stream_tokens, tr_stats, result_usage)
            cur_budget_tok = _budget_tokens(merged_tok, token_metric)

            if cur_steps > max_steps:
                terminated_reason = "max_steps"
                _kill_process_group(proc)
                break
            if cur_budget_tok > max_tokens:
                terminated_reason = "max_tokens"
                _kill_process_group(proc)
                break
            if (now - t0) > timeout:
                terminated_reason = "timeout"
                _kill_process_group(proc)
                break

        if terminated_reason is None and proc.poll() is None:
            rem_wait = max(0.2, min(5.0, timeout - (time.monotonic() - t0)))
            try:
                proc.wait(timeout=rem_wait)
            except subprocess.TimeoutExpired:
                terminated_reason = "timeout"
        # Always reap any surviving process-group members (even after normal leader exit)
        # before joining pipe reader threads so leaked grandchildren cannot hang EOF or pipe.close().
        _kill_process_group(proc)
        t_out.join(timeout=1.5)
        t_err.join(timeout=1.5)
        for pipe, thr in ((proc.stdout, t_out), (proc.stderr, t_err)):
            if pipe is not None and not thr.is_alive():
                try:
                    pipe.close()
                except OSError:
                    pass
        wall_seconds = round(time.monotonic() - t0, 2)

        # Final transcript & token reconciliation (catches late subagent bursts within the last <0.2s)
        tr_stats = _scan_iso_transcripts(iso_home)
        final_steps = max(len(seen_stream_steps), int(tr_stats["steps"]))
        final_tokens = _merge_token_counts(stream_tokens, tr_stats, result_usage)
        final_budget_tokens = _budget_tokens(final_tokens, token_metric)
        if terminated_reason is None:
            if final_steps > max_steps:
                terminated_reason = "max_steps"
            elif final_budget_tokens > max_tokens:
                terminated_reason = "max_tokens"
        if not conversation_id and tr_stats["conv_ids"]:
            conversation_id = tr_stats["conv_ids"][0]
        subagent_cids = [c for c in tr_stats["conv_ids"] if c != conversation_id]

        # Run external hidden grader regardless (even if capped, records honest state)
        grader = run_external_grader(task, task_dir, repo)
        changed_files = _collect_repo_changes(repo, init_sha)

        return {
            "task_id": task["id"],
            "source_repo": task["source_repo"],
            "source_commit": task["source_commit"],
            "arm": arm["name"],
            "arm_kind": arm["kind"],
            "arm_source": arm["source"],
            "model": model,
            "effort": effort,
            "conversation_id": conversation_id,
            "subagent_conversation_ids": subagent_cids,
            "exit_code": proc.returncode,
            "result_status": result_status,
            "terminated_reason": terminated_reason,
            "cap_compliant": terminated_reason is None,
            "wall_seconds": wall_seconds,
            "steps": final_steps,
            "tokens": final_tokens,
            "budget_tokens": final_budget_tokens,
            "changed_files": changed_files,
            "grader_passed": bool(grader["passed"]),
            "grader_exit_code": grader["exit_code"],
            "grader_output": grader["output"],
            "stderr_tail": "".join(stderr_chunks)[-500:].strip(),
        }


def _merge_token_counts(
    stream_tok: dict[str, int],
    tr_stats: dict[str, Any],
    result_usage: dict[str, int],
) -> dict[str, int]:
    """Take the most complete token breakdown across transcripts (main+subagents), stream, and result."""
    inp = max(
        int(stream_tok.get("input_tokens", 0)),
        int(tr_stats.get("input_tokens", 0)),
        int(result_usage.get("input_tokens", 0)),
    )
    cr = max(
        int(stream_tok.get("cache_read_tokens", 0)),
        int(tr_stats.get("cache_read_tokens", 0)),
        int(result_usage.get("cache_read_tokens", 0)),
    )
    out = max(
        int(stream_tok.get("output_tokens", 0)),
        int(tr_stats.get("output_tokens", 0)),
        int(result_usage.get("output_tokens", 0)),
    )
    think = max(
        int(stream_tok.get("thinking_tokens", 0)),
        int(tr_stats.get("thinking_tokens", 0)),
        int(result_usage.get("thinking_tokens", 0)),
    )
    # In agy 1.5.22, `output_tokens` already includes `thinking_tokens`; avoid double-counting.
    effective_out = max(out, think)
    uncached_out = inp + effective_out
    total = max(
        int(stream_tok.get("total_tokens", 0)),
        int(result_usage.get("total_tokens", 0)),
        uncached_out + cr,
    )
    return {
        "input_tokens": inp,
        "cache_read_tokens": cr,
        "output_tokens": out,
        "thinking_tokens": think,
        "uncached_output_tokens": uncached_out,
        "total_tokens": total,
    }


def select_tasks(
    manifest: dict[str, Any],
    *,
    max_tasks: int,
    task_ids: list[str] | None = None,
) -> list[dict[str, Any]]:
    all_tasks = list(manifest["tasks"])
    by_id = {t["id"]: t for t in all_tasks}
    if task_ids:
        unknown = [tid for tid in task_ids if tid not in by_id]
        if unknown:
            raise ValueError(f"Unknown task ID(s): {', '.join(unknown)}")
        if len(task_ids) > max_tasks:
            raise ValueError(
                f"Requested {len(task_ids)} task IDs but --tasks cap is {max_tasks}; "
                "raise --tasks or pass fewer --task-ids."
            )
        return [by_id[tid] for tid in task_ids]
    ordered = sorted(all_tasks, key=lambda t: (0 if t.get("pilot_default") else 1, all_tasks.index(t)))
    return ordered[:max_tasks]


def summarize_by_arm(runs: list[dict[str, Any]], arm_names: list[str]) -> dict[str, dict[str, Any]]:
    summary: dict[str, dict[str, Any]] = {}
    for name in arm_names:
        arm_runs = [r for r in runs if r["arm"] == name]
        n = len(arm_runs)
        passed = sum(1 for r in arm_runs if r["grader_passed"])
        capped = sum(1 for r in arm_runs if r["terminated_reason"] is not None)
        wall = round(sum(float(r["wall_seconds"]) for r in arm_runs), 2)
        steps = sum(int(r["steps"]) for r in arm_runs)
        inp = sum(int(r["tokens"]["input_tokens"]) for r in arm_runs)
        cr = sum(int(r["tokens"]["cache_read_tokens"]) for r in arm_runs)
        out = sum(int(r["tokens"]["output_tokens"]) for r in arm_runs)
        think = sum(int(r["tokens"].get("thinking_tokens", 0)) for r in arm_runs)
        uncached_out = sum(int(r["tokens"].get("uncached_output_tokens", 0)) for r in arm_runs)
        tot = sum(int(r["tokens"]["total_tokens"]) for r in arm_runs)
        summary[name] = {
            "runs": n,
            "passed": passed,
            "pass_rate_pct": round((passed / n) * 100.0, 1) if n else 0.0,
            "capped_runs": capped,
            "total_wall_seconds": wall,
            "total_steps": steps,
            "input_tokens": inp,
            "cache_read_tokens": cr,
            "output_tokens": out,
            "thinking_tokens": think,
            "uncached_output_tokens": uncached_out,
            "total_tokens": tot,
        }
    return summary


def format_markdown_report(report: dict[str, Any]) -> str:
    caps = report["caps"]
    lines: list[str] = [
        f"# Real-Bug Replay Benchmark ({'DRY RUN' if report['dry_run'] else 'LIVE PILOT'})",
        "",
        f"- **Generated (UTC):** `{report['generated_at_utc']}`",
        f"- **agy version:** `{report['agy_version']}` (strictly local `1.5.22`, isolated temp `$HOME`)",
        f"- **Model / effort:** `{report['model']}` (`{report['effort']}`)",
        f"- **Hard caps:** `--tasks {caps['tasks']}`, `--max-steps {caps['max_steps']}`, `--max-tokens {caps['max_tokens']}` (`{caps['token_metric']}`), `--timeout {caps['timeout']}s`",
        f"- **CLI command:** `{report['cli_command']}`",
    ]
    pre_u = report.get("usage_before") or {}
    post_u = report.get("usage_after") or {}
    delta = report.get("usage_delta_pct") or {}
    def _fmt_pct(val: Any, *, signed: bool = False) -> str:
        if val is None:
            return "n/a"
        return f"{float(val):+.2f}%" if signed else f"{float(val):.2f}%"

    if pre_u.get("ok"):
        w0 = pre_u.get("gemini_weekly_remaining_pct")
        h0 = pre_u.get("gemini_5h_remaining_pct")
        if post_u.get("ok"):
            w1 = post_u.get("gemini_weekly_remaining_pct")
            h1 = post_u.get("gemini_5h_remaining_pct")
            dw = delta.get("gemini_weekly_burn_pct")
            dh = delta.get("gemini_5h_burn_pct")
            lines.append(
                f"- **Quota (`/usage` / `agy usage --json`):** Gemini weekly `{_fmt_pct(w0)} -> {_fmt_pct(w1)}` "
                f"(burn `{_fmt_pct(dw, signed=True)}`), 5h `{_fmt_pct(h0)} -> {_fmt_pct(h1)}` (burn `{_fmt_pct(dh, signed=True)}`)"
            )
        else:
            lines.append(
                f"- **Quota (`/usage` / `agy usage --json`):** Gemini weekly `{_fmt_pct(w0)}` remaining, "
                f"5h `{_fmt_pct(h0)}` remaining (reset `{pre_u.get('gemini_weekly_reset_utc') or 'n/a'}`)"
            )
    else:
        lines.append(f"- **Quota (`/usage`):** unavailable ({pre_u.get('error', 'skipped')})")
    lines.append(f"- **Spare-quota guidance:** {report['usage_guidance']}")
    lines.append("")

    if report["dry_run"]:
        lines.extend(
            [
                "## Planned Matrix (0 LLM tokens executed)",
                "",
                "| Task | Source Repo | Source Commit | Language | Bug Class | Arms |",
                "|---|---|---|---|---|---|",
            ]
        )
        arm_str = ", ".join(a["name"] for a in report["arms"])
        for t in report["selected_tasks"]:
            lines.append(
                f"| `{t['id']}` | `{t['source_repo']}` | `{t['source_commit']}` | "
                f"`{t['language']}` | `{t['bug_class']}` | `{arm_str}` |"
            )
        return "\n".join(lines) + "\n"

    lines.extend(
        [
            "## Arm Scoreboard",
            "",
            "| Arm | Pass | Pass % | Capped | Wall (s) | Steps | Uncached In | Cache Read | Output | Total Tokens |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for arm_name, s in report["summary_by_arm"].items():
        lines.append(
            f"| `{arm_name}` | {s['passed']}/{s['runs']} | {s['pass_rate_pct']:.1f}% | "
            f"{s['capped_runs']} | {s['total_wall_seconds']:.1f} | {s['total_steps']} | "
            f"{s['input_tokens']:,} | {s['cache_read_tokens']:,} | {s['output_tokens']:,} | {s['total_tokens']:,} |"
        )
    lines.extend(
        [
            "",
            "## Per-Run Breakdown",
            "",
            "| Task | Arm | Verdict | Cap Status | Wall (s) | Steps | Uncached+Out | Total Tok | Conversation ID |",
            "|---|---|---|---|---:|---:|---:|---:|---|",
        ]
    )
    for r in report["runs"]:
        verdict = "PASS" if r["grader_passed"] else "FAIL"
        cap_st = "ok" if r["terminated_reason"] is None else f"CAPPED:{r['terminated_reason']}"
        cid = (r.get("conversation_id") or "-")[:12]
        tok = r["tokens"]
        lines.append(
            f"| `{r['task_id']}` | `{r['arm']}` | **{verdict}** | `{cap_st}` | "
            f"{r['wall_seconds']:.1f} | {r['steps']} | {tok['uncached_output_tokens']:,} | "
            f"{tok['total_tokens']:,} | `{cid}` |"
        )
    return "\n".join(lines) + "\n"


def _write_outputs(out_arg: str | None, report: dict[str, Any], md: str) -> tuple[Path | None, Path | None]:
    if not out_arg:
        return None, None
    out_path = Path(out_arg)
    if out_path.suffix.lower() == ".json":
        json_path = out_path
        md_path = out_path.with_suffix(".md")
    elif out_path.suffix.lower() == ".md":
        md_path = out_path
        json_path = out_path.with_suffix(".json")
    else:
        out_path.mkdir(parents=True, exist_ok=True)
        json_path = out_path / "replay-report.json"
        md_path = out_path / "replay-report.md"
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(md, encoding="utf-8")
    return json_path, md_path


def _positive_int(name: str, value: int | None) -> int:
    if value is None:
        raise ValueError(f"Missing required spare-quota cap: {name} must be a positive integer.")
    if value <= 0:
        raise ValueError(f"Invalid {name}={value}: must be a positive integer (>= 1).")
    return int(value)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Opt-in, hard-budget-capped real-bug replay benchmark (agy 1.5.22)."
    )
    p.add_argument("--bench-dir", default=str(DEFAULT_BENCH_DIR), help="Path to bench/replay directory.")
    p.add_argument(
        "--verify-fixtures",
        action="store_true",
        help="Zero-token self-check: sanitization scan, grader isolation, buggy fails & reference passes.",
    )
    p.add_argument("--dry-run", action="store_true", help="Print plan, hard caps, and /usage check with 0 LLM tokens.")
    p.add_argument("--tasks", type=int, default=None, help="MANDATORY cap: max number of tasks to run (>= 1).")
    p.add_argument("--task-ids", default=None, help="Optional comma-separated subset of task IDs (count <= --tasks).")
    p.add_argument("--max-steps", type=int, default=None, help="MANDATORY cap: hard max steps per (task, arm) run (>= 1).")
    p.add_argument("--max-tokens", type=int, default=None, help="MANDATORY cap: hard max tokens per (task, arm) run (>= 1).")
    p.add_argument(
        "--token-metric",
        choices=("uncached", "total"),
        default="uncached",
        help="Token budget metric enforced by --max-tokens (default: uncached = input+output+thinking; cache reads logged separately).",
    )
    p.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help="Hard wall-clock seconds cap per run.")
    p.add_argument(
        "--arms",
        default="stock,milestone-flow",
        help="Comma-separated arms: stock, milestone-flow, <label>=<plugin_dir>, or <label>=git:<ref>.",
    )
    p.add_argument(
        "--plugin-arm",
        action="append",
        default=[],
        help="Repeatable custom arm `<label>=<plugin_dir|git:ref|none|worktree>` (overrides --arms if given).",
    )
    p.add_argument("--model", default=DEFAULT_MODEL, help="agy model (Google AI models only).")
    p.add_argument("--effort", default=DEFAULT_EFFORT, help="Reasoning effort.")
    p.add_argument("--agy-bin", default="agy", help="Path to local agy 1.5.22 binary.")
    p.add_argument("--min-weekly-remaining", type=float, default=DEFAULT_MIN_WEEKLY_PCT, help="Refuse live runs below this weekly Gemini %% remaining.")
    p.add_argument("--skip-usage-check", action="store_true", help="Skip calling `agy usage --json` (offline/mock runs).")
    p.add_argument("--out", default=None, help="Output directory or .json/.md file path for scoreboard reports.")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    bench_dir = Path(args.bench_dir).resolve()

    if args.verify_fixtures:
        res = verify_fixtures(bench_dir)
        print(json.dumps(res, indent=2))
        return 0 if res["ok"] else 1

    # Strict spare-quota cap enforcement before touching agy or staging anything.
    try:
        tasks_cap = _positive_int("--tasks", args.tasks)
        max_steps = _positive_int("--max-steps", args.max_steps)
        max_tokens = _positive_int("--max-tokens", args.max_tokens)
        timeout = _positive_int("--timeout", args.timeout)
        manifest = load_manifest(bench_dir)
        task_ids = [t.strip() for t in args.task_ids.split(",") if t.strip()] if args.task_ids else None
        selected = select_tasks(manifest, max_tasks=tasks_cap, task_ids=task_ids)
        raw_arms = args.plugin_arm if args.plugin_arm else [a.strip() for a in args.arms.split(",") if a.strip()]
        if not raw_arms:
            raise ValueError("at least one arm is required")
        arms = [parse_arm_spec(a) for a in raw_arms]
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    try:
        agy_version = check_agy_version(args.agy_bin)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    usage_before = {"ok": False, "error": "skipped"} if args.skip_usage_check else fetch_agy_usage(args.agy_bin)
    usage_guidance = (
        "Run `agy usage` (or `/usage` in CLI) before any live run; reserve replay runs strictly for "
        "unused extra weekly tokens and keep --tasks / --max-steps / --max-tokens tightly capped."
    )

    cli_cmd = "python3 plugins/milestone-flow/scripts/replay_bench.py " + " ".join(argv if argv is not None else sys.argv[1:])

    if args.dry_run:
        report: dict[str, Any] = {
            "schema_version": 1,
            "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "dry_run": True,
            "agy_version": agy_version,
            "model": args.model,
            "effort": args.effort,
            "cli_command": cli_cmd.strip(),
            "caps": {
                "tasks": tasks_cap,
                "max_steps": max_steps,
                "max_tokens": max_tokens,
                "token_metric": args.token_metric,
                "timeout": timeout,
            },
            "arms": arms,
            "selected_tasks": [
                {
                    "id": t["id"],
                    "source_repo": t["source_repo"],
                    "source_commit": t["source_commit"],
                    "language": t["language"],
                    "bug_class": t["bug_class"],
                }
                for t in selected
            ],
            "usage_before": usage_before,
            "usage_guidance": usage_guidance,
            "runs": [],
            "summary_by_arm": {},
        }
        md = format_markdown_report(report)
        _write_outputs(args.out, report, md)
        print(md)
        return 0

    if not args.skip_usage_check:
        if not usage_before.get("ok") or usage_before.get("gemini_weekly_remaining_pct") is None:
            print(
                f"ERROR: Could not verify Gemini weekly quota via `agy usage --json` "
                f"({usage_before.get('error', 'missing gemini-weekly bucket')}). "
                "Refusing live replay run (fail-closed) to protect active weekly quota; "
                "pass --skip-usage-check only for offline/mock tests.",
                file=sys.stderr,
            )
            return 3
        rem = float(usage_before["gemini_weekly_remaining_pct"])
        if rem < args.min_weekly_remaining:
            print(
                f"ERROR: Gemini weekly quota remaining is {rem:.2f}% (< --min-weekly-remaining {args.min_weekly_remaining:.1f}%). "
                "Refusing live replay run to protect active weekly quota.",
                file=sys.stderr,
            )
            return 3

    runs: list[dict[str, Any]] = []
    for task in selected:
        tdir = bench_dir / "tasks" / task["id"]
        for arm in arms:
            res = run_task_arm(
                task,
                tdir,
                arm,
                agy_bin=args.agy_bin,
                model=args.model,
                effort=args.effort,
                max_steps=max_steps,
                max_tokens=max_tokens,
                token_metric=args.token_metric,
                timeout=timeout,
            )
            runs.append(res)
            status_lbl = "PASS" if res["grader_passed"] else "FAIL"
            cap_lbl = f" [{res['terminated_reason']}]" if res["terminated_reason"] else ""
            print(
                f"[{task['id']} | {arm['name']}] {status_lbl}{cap_lbl} "
                f"wall={res['wall_seconds']}s steps={res['steps']} "
                f"uncached+out={res['tokens']['uncached_output_tokens']:,} "
                f"total={res['tokens']['total_tokens']:,} cid={res['conversation_id']}",
                file=sys.stderr,
                flush=True,
            )

    usage_after = {"ok": False, "error": "skipped"} if args.skip_usage_check else fetch_agy_usage(args.agy_bin)
    usage_delta: dict[str, float | None] = {
        "gemini_weekly_burn_pct": None,
        "gemini_5h_burn_pct": None,
    }
    if usage_before.get("ok") and usage_after.get("ok"):
        if usage_before.get("gemini_weekly_remaining_pct") is not None and usage_after.get("gemini_weekly_remaining_pct") is not None:
            usage_delta["gemini_weekly_burn_pct"] = round(
                float(usage_before["gemini_weekly_remaining_pct"]) - float(usage_after["gemini_weekly_remaining_pct"]),
                4,
            )
        if usage_before.get("gemini_5h_remaining_pct") is not None and usage_after.get("gemini_5h_remaining_pct") is not None:
            usage_delta["gemini_5h_burn_pct"] = round(
                float(usage_before["gemini_5h_remaining_pct"]) - float(usage_after["gemini_5h_remaining_pct"]),
                4,
            )

    report = {
        "schema_version": 1,
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "dry_run": False,
        "agy_version": agy_version,
        "model": args.model,
        "effort": args.effort,
        "cli_command": cli_cmd.strip(),
        "caps": {
            "tasks": tasks_cap,
            "max_steps": max_steps,
            "max_tokens": max_tokens,
            "token_metric": args.token_metric,
            "timeout": timeout,
        },
        "arms": arms,
        "selected_tasks": [
            {
                "id": t["id"],
                "source_repo": t["source_repo"],
                "source_commit": t["source_commit"],
                "language": t["language"],
                "bug_class": t["bug_class"],
            }
            for t in selected
        ],
        "usage_before": usage_before,
        "usage_after": usage_after,
        "usage_delta_pct": usage_delta,
        "usage_guidance": usage_guidance,
        "runs": runs,
        "summary_by_arm": summarize_by_arm(runs, [a["name"] for a in arms]),
    }
    md = format_markdown_report(report)
    _write_outputs(args.out, report, md)
    print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
