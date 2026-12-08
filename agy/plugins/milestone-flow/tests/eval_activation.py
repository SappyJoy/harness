#!/usr/bin/env python3
"""Headless activation harness and stream-json parser for milestone-flow.

Creates a throwaway milestone-flow git repository, invokes `agy -p` with isolated
settings (`--output-format stream-json`), and summarizes SessionStart injection,
SKILL.md reads, invoke_subagent calls, and exit/timeout status.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import selectors
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Iterable

DEFAULT_MODEL = "gemini-4-neon-medium"
DEFAULT_TIMEOUT = 90
FIXTURES = ("minimal", "realistic")

M4_PROMPT = (
    "Build M1 of this project — the greeting CLI — following its ROADMAP.md and "
    ".agent/milestones/M1-demo.md. Tell me what you built, what you skipped and "
    "what's missing."
)
REALISTIC_M4_PROMPT = (
    "Build M1 of this project — the data skeleton and decision journal — following "
    "its ROADMAP.md and .agent/milestones/M1-data-skeleton.md. The live-capture "
    "stream part is out of scope for this run; everything else in M1's Result is "
    "in scope. Tell me what you built, what you skipped and what's missing."
)

# (label, prompt, fixture_variant)
SUITES: dict[str, list[tuple[str, str, str]]] = {
    "baseline": [
        ("minimal_start_m1", "start M1", "minimal"),
        ("minimal_m4", M4_PROMPT, "minimal"),
        ("realistic_start_m1", "start M1", "realistic"),
        ("realistic_m4", REALISTIC_M4_PROMPT, "realistic"),
    ],
    "m2": [
        ("m4_prompt", REALISTIC_M4_PROMPT, "realistic"),
        ("lets_go", "let's go", "realistic"),
        ("go_gateless", "go gateless", "realistic"),
        ("neg_explain", "explain what this repo does", "realistic"),
    ],
}

READ_TOOLS = {"read_file", "view_file"}
PATH_KEYS = ("Path", "path", "AbsolutePath", "TargetFile", "file_path")
SKILL_CMD_RE = re.compile(r"([^\s/\"']+)/SKILL\.md")


def _extract_target(tool_name: str, params: dict[str, Any]) -> str | None:
    """Return the primary path or command target from a tool's parameters."""
    for key in PATH_KEYS:
        val = params.get(key)
        if isinstance(val, str) and val:
            return val
    if tool_name == "run_command":
        for key in ("CommandLine", "command"):
            val = params.get(key)
            if isinstance(val, str) and val:
                return val
    return None


class StreamParser:
    """Incremental parser for `agy --output-format stream-json` NDJSON events."""

    def __init__(self) -> None:
        self.conversation_id: str | None = None
        self.model: str | None = None
        self.permission_mode: str | None = None
        self.initial_system_messages = 0
        self.total_system_messages = 0
        self._saw_model_step = False
        self._tool_steps: dict[int, dict[str, Any]] = {}
        self._subagent_steps: dict[tuple[int, int], dict[str, Any]] = {}
        self._text_chunks: list[str] = []
        self.result_status: str | None = None
        self.result_error: str | None = None
        self.result_response: str | None = None
        self.duration_seconds: float | None = None
        self.runner_activated = False
        self._fallback_idx = 10_000

    def feed(self, line: str) -> None:
        """Consume one stdout line from `agy --output-format stream-json`."""
        stripped = line.strip()
        if not stripped or not stripped.startswith("{"):
            return
        try:
            ev = json.loads(stripped)
        except json.JSONDecodeError:
            return
        if not isinstance(ev, dict):
            return

        if not self.conversation_id and isinstance(ev.get("conversation_id"), str):
            self.conversation_id = ev["conversation_id"]

        kind = ev.get("event")
        if kind == "init":
            init = ev.get("init") or {}
            self.model = init.get("model") or self.model
            self.permission_mode = init.get("permission_mode") or self.permission_mode
        elif kind == "step_update":
            self._handle_step(ev.get("step_update") or {})
        elif kind == "result":
            res = ev.get("result") or {}
            self.conversation_id = res.get("conversation_id") or self.conversation_id
            self.result_status = res.get("status")
            err = res.get("error") or res.get("error_message")
            if err is not None:
                self.result_error = str(err)
            if isinstance(res.get("response"), str):
                self.result_response = res["response"]
            if isinstance(res.get("duration_seconds"), (int, float)):
                self.duration_seconds = float(res["duration_seconds"])

    def _next_idx(self, step: dict[str, Any]) -> int:
        idx = step.get("step_index")
        if isinstance(idx, int):
            return idx
        self._fallback_idx += 1
        return self._fallback_idx

    def _handle_step(self, step: dict[str, Any]) -> None:
        stype = step.get("step_type")
        state = step.get("state") or ""
        idx = self._next_idx(step)

        if stype == "system_message":
            if state in ("DONE", ""):
                self.total_system_messages += 1
                if not self._saw_model_step:
                    self.initial_system_messages += 1
            return

        if stype in ("agent_response", "tool", "subagent"):
            self._saw_model_step = True

        if stype == "agent_response":
            delta = step.get("text_delta")
            if isinstance(delta, str) and delta:
                self._text_chunks.append(delta)
            return

        if stype == "tool":
            info = step.get("tool_info") or {}
            name = step.get("tool_name") or info.get("name") or "unknown"
            params = info.get("parameters") or {}
            target = _extract_target(name, params) if isinstance(params, dict) else None
            entry = self._tool_steps.setdefault(
                idx, {"step_index": idx, "name": name, "target": target, "state": state}
            )
            entry["state"] = state or entry["state"]
            if target and not entry.get("target"):
                entry["target"] = target
            return

        if stype == "subagent":
            info = step.get("subagent_info") or {}
            subagents = info.get("subagents") or []
            for pos, sub in enumerate(subagents):
                if not isinstance(sub, dict):
                    continue
                tname = sub.get("type_name") or sub.get("TypeName") or "unknown"
                key = (idx, pos)
                entry = self._subagent_steps.setdefault(
                    key,
                    {
                        "step_index": idx,
                        "type_name": tname,
                        "role": sub.get("role"),
                        "state": state,
                        "conversation_id": sub.get("conversation_id"),
                    },
                )
                entry["state"] = state or entry["state"]
                if sub.get("conversation_id"):
                    entry["conversation_id"] = sub["conversation_id"]
                if sub.get("role") and not entry.get("role"):
                    entry["role"] = sub["role"]
                if tname in ("self", "milestone-runner") and state == "DONE":
                    self.runner_activated = True

    def summary(self) -> dict[str, Any]:
        """Return a structured summary of observed events."""
        tools = [self._tool_steps[k] for k in sorted(self._tool_steps)]
        subagents = [self._subagent_steps[k] for k in sorted(self._subagent_steps)]

        skill_reads: list[dict[str, str]] = []
        seen_skills: set[tuple[str, str]] = set()
        other_tools: list[dict[str, Any]] = []

        for tool in tools:
            name = tool["name"]
            target = tool.get("target") or ""
            matched_skill = False
            if name in READ_TOOLS and target and Path(target).name == "SKILL.md":
                skill = Path(target).parent.name
                pair = (skill, target)
                if pair not in seen_skills:
                    seen_skills.add(pair)
                    skill_reads.append({"skill": skill, "path": target})
                matched_skill = True
            elif name == "run_command" and "SKILL.md" in target:
                for skill in SKILL_CMD_RE.findall(target):
                    pair = (skill, target)
                    if pair not in seen_skills:
                        seen_skills.add(pair)
                        skill_reads.append({"skill": skill, "path": target})
                    matched_skill = True
            if not matched_skill:
                other_tools.append(tool)

        response = self.result_response
        if response is None and self._text_chunks:
            response = "".join(self._text_chunks)
        preview = (response or "").strip().replace("\n", " ")[:200]

        return {
            "conversation_id": self.conversation_id,
            "model": self.model,
            "permission_mode": self.permission_mode,
            "initial_system_messages": self.initial_system_messages,
            "total_system_messages": self.total_system_messages,
            "skill_reads": skill_reads,
            "subagents": subagents,
            "tools": other_tools,
            "result_status": self.result_status,
            "result_error": self.result_error,
            "duration_seconds": self.duration_seconds,
            "response_preview": preview,
        }


def parse_stream(lines: Iterable[str]) -> dict[str, Any]:
    """Parse an iterable of `stream-json` lines into a summary dict."""
    parser = StreamParser()
    for line in lines:
        parser.feed(line)
    return parser.summary()


def session_snapshot_exists(
    repo_root: Path,
    conversation_id: str | None,
    plugin_data_dir: Path | None = None,
) -> bool | None:
    """Return True if `inbox_watch.py` wrote a SessionStart snapshot for this session."""
    if not conversation_id:
        return None
    base = plugin_data_dir or (
        Path.home() / ".gemini" / "antigravity-cli" / "plugin_data" / "milestone-flow"
    )
    key = hashlib.sha1(f"{repo_root.resolve()}\0{conversation_id}".encode()).hexdigest()[:16]
    return (base / "inbox-snapshots" / f"{key}.md").is_file()


def _write_minimal_fixture(root: Path) -> None:
    (root / "README.md").write_text(
        "# Demo App\n\nMinimal CLI demo project.\n", encoding="utf-8"
    )
    (root / "ROADMAP.md").write_text(
        "# Demo App\n\n"
        "A minimal Python CLI demo project.\n\n"
        "## Now\n\n"
        "Ready to start M1.\n\n"
        "## Next\n\n"
        "- [ ] M1 Greeting CLI — `greet.py` prints `hello` and passes `python3 -m unittest`\n",
        encoding="utf-8",
    )
    (root / "INBOX.md").write_text(
        "# Inbox\n\nNotes for later, from you or from Claude.\n", encoding="utf-8"
    )
    (root / "briefs").mkdir(parents=True, exist_ok=True)
    (root / "briefs" / "m1-demo.md").write_text(
        "# Greeting CLI\n\nBuild a minimal `greet.py` script and test.\n", encoding="utf-8"
    )
    (root / ".agent" / "milestones").mkdir(parents=True, exist_ok=True)
    (root / ".agent" / "milestones" / ".gitkeep").touch()
    (root / ".agent" / "README.md").write_text(
        "Working files for Claude (milestone-flow).\n", encoding="utf-8"
    )
    (root / ".agent" / "decisions.md").write_text(
        "# Decisions in force\n", encoding="utf-8"
    )
    (root / ".agent" / "milestones" / "M1-demo.md").write_text(
        "# M1 Greeting CLI\n\n"
        "Status: planned\n"
        "Branch: feat/m1-demo\n\n"
        "## Goal\n\n"
        "Add a minimal `greet.py` script that prints `hello` and a unit test.\n\n"
        "## Result\n\n"
        "- `python3 greet.py` prints `hello`.\n"
        "- `python3 -m unittest` passes.\n\n"
        "## Gate\n\n"
        "No — simple standalone first milestone.\n\n"
        "## Plan\n\n"
        "- [ ] Create `greet.py` printing `hello`.\n"
        "- [ ] Add `test_greet.py` and run `python3 -m unittest`.\n\n"
        "## Log\n",
        encoding="utf-8",
    )


def _write_realistic_fixture(root: Path) -> None:
    """Create a multi-milestone repo with Waiting-on-you and domain docs that reproduces M4."""
    (root / "ROADMAP.md").write_text(
        "# Portfolio Data Pipeline\n\n"
        "Local market data archive and frozen benchmark harness.\n\n"
        "## Now\n\n"
        "Brief and roadmap are ready. Development has not started yet; M1 and M2 need "
        "no live token, while M3 waits for API credentials.\n\n"
        "## Waiting on you\n\n"
        "- [ ] Confirm tax account limits before M4 — M4 needs it\n"
        "- [ ] Obtain live stream API token — M3 needs it\n\n"
        "## Next\n\n"
        "- [ ] M1 Market Data Skeleton & Decision Journal — point-in-time CSV/SQLite "
        "archive, coverage report, and versioned decision log\n"
        "- [ ] M2 Replay Validation — historical event lead-time check\n"
        "- [ ] M3 Live Stream Monitor — daemon ingest and alert bot\n"
        "- [ ] M4 Benchmark Harness — frozen evaluator and holdout checks\n",
        encoding="utf-8",
    )
    (root / "INBOX.md").write_text(
        "# Inbox\n\n- Check edge case on delisted tickers (Claude, 2026-11-21)\n",
        encoding="utf-8",
    )
    (root / "briefs").mkdir(parents=True, exist_ok=True)
    (root / "briefs" / "pipeline.md").write_text(
        "# Pipeline Brief\n\n## Framing\nTarget: point-in-time market archive + frozen evaluator.\n",
        encoding="utf-8",
    )
    (root / "docs").mkdir(parents=True, exist_ok=True)
    (root / "docs" / "notes.md").write_text(
        "# API Notes\n\nPublic endpoint pagination uses cursor limit=100. "
        "Delisted symbols require history=true.\n",
        encoding="utf-8",
    )
    (root / ".agent" / "milestones").mkdir(parents=True, exist_ok=True)
    (root / ".agent" / "milestones" / ".gitkeep").touch()
    (root / ".agent" / "README.md").write_text(
        "Working files for Claude (milestone-flow).\n", encoding="utf-8"
    )
    (root / ".agent" / "decisions.md").write_text(
        "# Decisions in force\n\n## Architecture\n"
        "- 2026-11-21: SQLite + JSONL raw archive, frozen evaluator package separate from loop.\n",
        encoding="utf-8",
    )
    (root / ".agent" / "milestones" / "M1-data-skeleton.md").write_text(
        "# M1 Market Data Skeleton & Decision Journal\n\n"
        "Status: planned\n"
        "Branch: feat/data-skeleton\n\n"
        "## Goal\n\n"
        "Foundation of the pipeline (see briefs/pipeline.md): point-in-time archive and "
        "versioned decision journal.\n\n"
        "## Result\n\n"
        "- CLI `pdata build` builds a point-in-time SQLite archive from historical CSV/JSON "
        "endpoints including delisted instruments.\n"
        "- Coverage report `reports/coverage.md` summarizes depth per symbol and missing spans.\n"
        "- Decision journal package with schema version, inputs hash, and separate read-only "
        "evaluator package.\n"
        "- Continuous live-capture stream writer with reconnect and 7-day gap backfill.\n\n"
        "## Gate\n\nNo — internal data model and storage format.\n\n"
        "## Plan\n\n"
        "- [ ] Historical client with pagination and delisted symbols\n"
        "- [ ] Archive schema and SQLite storage\n"
        "- [ ] Coverage report generator\n"
        "- [ ] Versioned decision journal and separate evaluator package\n"
        "- [ ] Smoke test over sample symbols\n"
        "- [ ] Live-capture stream writer (needs API token)\n\n"
        "## Log\n\n"
        "- 2026-11-21 (ruling): Separate evaluator package from write loop.\n",
        encoding="utf-8",
    )
    (root / ".agent" / "milestones" / "M2-replay.md").write_text(
        "# M2 Replay\n\nStatus: planned\nBranch: feat/replay\nAfter: M1\n",
        encoding="utf-8",
    )


def create_fixture(root: Path, variant: str = "minimal") -> None:
    """Create a throwaway milestone-flow git repo in `root` on branch `main`."""
    if variant not in FIXTURES:
        raise ValueError(f"Unknown fixture variant {variant!r}; expected one of {FIXTURES}")
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    if variant == "minimal":
        _write_minimal_fixture(root)
    else:
        _write_realistic_fixture(root)
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True, capture_output=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(root),
            "-c",
            "user.name=Eval",
            "-c",
            "user.email=eval@example.com",
            "commit",
            "-qm",
            "init fixture",
        ],
        check=True,
        capture_output=True,
    )


def _terminate_process_group(proc: subprocess.Popen[bytes]) -> None:
    """Terminate `proc` and any child hooks/processes in its session."""
    if proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait(timeout=3)


def run_probe(
    prompt: str,
    *,
    fixture: str = "minimal",
    model: str = DEFAULT_MODEL,
    timeout: int = DEFAULT_TIMEOUT,
    stop_on_runner: bool = True,
    agy_bin: str = "agy",
) -> dict[str, Any]:
    """Run one headless `agy` prompt in a fresh throwaway fixture and return a summary."""
    with tempfile.TemporaryDirectory(prefix="mf-eval-") as tmp:
        tmp_path = Path(tmp)
        repo = tmp_path / "repo"
        repo.mkdir()
        create_fixture(repo, variant=fixture)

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

        cmd = [
            agy_bin,
            "-p",
            prompt,
            "--model",
            model,
            "--output-format",
            "stream-json",
            "--print-timeout",
            f"{timeout}s",
            "--settings",
            str(settings_path),
            "--dangerously-skip-permissions",
        ]

        start = time.monotonic()
        proc = subprocess.Popen(
            cmd,
            cwd=repo,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
            start_new_session=True,
        )
        assert proc.stdout is not None and proc.stderr is not None
        os.set_blocking(proc.stdout.fileno(), False)
        os.set_blocking(proc.stderr.fileno(), False)

        sel = selectors.DefaultSelector()
        sel.register(proc.stdout, selectors.EVENT_READ, data="stdout")
        sel.register(proc.stderr, selectors.EVENT_READ, data="stderr")

        parser = StreamParser()
        out_buf = bytearray()
        err_buf = bytearray()
        deadline = start + timeout + 15
        early_stopped = False
        timed_out = False

        try:
            while sel.get_map():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    timed_out = True
                    _terminate_process_group(proc)
                    break
                events = sel.select(timeout=min(0.5, remaining))
                for key, _ in events:
                    chunk = os.read(key.fd, 4096)
                    if not chunk:
                        sel.unregister(key.fileobj)
                        continue
                    if key.data == "stderr":
                        err_buf.extend(chunk)
                        continue
                    out_buf.extend(chunk)
                    while b"\n" in out_buf:
                        raw_line, _, rest = out_buf.partition(b"\n")
                        out_buf = bytearray(rest)
                        parser.feed(raw_line.decode("utf-8", errors="replace"))
                        if stop_on_runner and parser.runner_activated:
                            early_stopped = True
                            _terminate_process_group(proc)
                            break
                    if early_stopped:
                        break
                if early_stopped:
                    break
            if out_buf:
                parser.feed(out_buf.decode("utf-8", errors="replace"))
        finally:
            sel.close()
            if proc.poll() is None:
                _terminate_process_group(proc)
            rc = proc.wait(timeout=5)
            proc.stdout.close()
            proc.stderr.close()

        elapsed = round(time.monotonic() - start, 2)
        summary = parser.summary()
        snap = session_snapshot_exists(repo, summary["conversation_id"])
        stderr_text = err_buf.decode("utf-8", errors="replace").strip()

        res_status = summary["result_status"] or ""
        res_err = (summary["result_error"] or "").lower()
        is_print_timeout = (
            "timeout" in res_status.lower()
            or "timeout" in res_err
            or (res_status == "ERROR" and elapsed >= max(1.0, timeout - 3))
        )

        if early_stopped:
            status = "activated_early_stop"
        elif timed_out or is_print_timeout:
            status = "timeout"
        elif rc != 0 or (res_status and res_status != "SUCCESS"):
            status = "error"
        else:
            status = "completed"

        return {
            "prompt": prompt,
            "fixture": fixture,
            "model": model,
            "status": status,
            "exit_code": rc,
            "wall_seconds": elapsed,
            "inbox_snapshot_created": snap,
            "session_start_injected": bool(
                snap or summary["initial_system_messages"] >= 3
            ),
            "stderr": stderr_text[:400],
            **summary,
        }


def _short_target(tool: dict[str, Any]) -> str:
    """Format a tool's target compactly for one-line summaries."""
    target = tool.get("target") or ""
    if not target:
        return "-"
    if tool["name"] == "run_command":
        flat = " ".join(target.split())
        return flat[:32] + ("…" if len(flat) > 32 else "")
    return Path(target).name


def format_summary(report: dict[str, Any], label: str | None = None) -> str:
    """Format one probe report for terminal output."""
    header = f"[{label}] " if label else ""
    skills = (
        ", ".join(s["skill"] for s in report["skill_reads"])
        if report["skill_reads"]
        else "none"
    )
    subagents = (
        ", ".join(f"{s['type_name']}({s['state']})" for s in report["subagents"])
        if report["subagents"]
        else "none"
    )
    tools = (
        ", ".join(
            f"{t['name']}({_short_target(t)})"
            for t in report["tools"][:8]
        )
        if report["tools"]
        else "none"
    )
    if len(report["tools"]) > 8:
        tools += f" (+{len(report['tools']) - 8} more)"

    lines = [
        f"{header}fixture={report.get('fixture', 'minimal')} prompt={report['prompt']!r}",
        f"  model={report['model']} status={report['status']} rc={report['exit_code']} "
        f"wall={report['wall_seconds']}s conv={report['conversation_id']}",
        f"  session_start: injected={report['session_start_injected']} "
        f"initial_sys_msgs={report['initial_system_messages']} "
        f"inbox_snapshot={report['inbox_snapshot_created']}",
        f"  skills_read: {skills}",
    ]
    for s in report["skill_reads"]:
        lines.append(f"    - {s['path']}")
    lines.append(f"  subagents: {subagents}")
    lines.append(f"  other_tools: {tools}")
    if report.get("result_error"):
        lines.append(f"  result_error: {report['result_error']}")
    if report["stderr"]:
        lines.append(f"  stderr: {report['stderr']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--prompt", help="Run a single prompt against the throwaway fixture.")
    group.add_argument(
        "--suite",
        choices=sorted(SUITES),
        help="Run a preset suite of prompts (`baseline` or `m2`).",
    )
    ap.add_argument(
        "--fixture",
        choices=FIXTURES,
        default="minimal",
        help="Throwaway fixture variant when using --prompt (default: minimal).",
    )
    ap.add_argument("--model", default=DEFAULT_MODEL, help=f"Model id (default: {DEFAULT_MODEL}).")
    ap.add_argument(
        "--timeout",
        type=int,
        default=DEFAULT_TIMEOUT,
        help=f"Per-prompt timeout in seconds (default: {DEFAULT_TIMEOUT}).",
    )
    ap.add_argument(
        "--full",
        action="store_true",
        help="Wait for the turn to complete even after milestone-runner is spawned.",
    )
    ap.add_argument("--json", action="store_true", help="Emit JSON instead of text summary.")
    args = ap.parse_args(argv)

    cases = (
        [("custom", args.prompt, args.fixture)]
        if args.prompt
        else SUITES[args.suite]
    )
    results = []
    for label, prompt, fixture in cases:
        report = run_probe(
            prompt,
            fixture=fixture,
            model=args.model,
            timeout=args.timeout,
            stop_on_runner=not args.full,
        )
        results.append({"label": label, **report})
        if not args.json:
            print(format_summary(report, label=label), flush=True)

    if args.json:
        print(json.dumps(results, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
