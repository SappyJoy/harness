#!/usr/bin/env python3
"""Live empirical A/B harness for milestone-flow orchestrator delegation & hook isolation.

Runs headless `agy -p` inside throwaway milestone-flow git repositories using an
isolated temporary `$HOME` that stages the working tree's `plugins/milestone-flow/`
(never touching `~/.gemini/config/plugins/`). Compares enforcement arms:

- `prompt-only`: updated `SESSION_NOTE` + `milestone` skill, `PreToolUse` guard off
- `pretool-hard`: `PreToolUse` hard block (denies every non-workflow edit in main chat)

across 3 positive ad-hoc code requests (`inbox_pick_empty_next`, `adhoc_bug_fix`,
`quick_demo_edit`) and 3 negative controls (`neg_readonly_explain`, `neg_workflow_docs`,
`neg_subagent_edit`), recording real `conversation_id`s, tool calls, hook denials,
subagent `SessionStart` leak checks, repo diffs, and PASS/FAIL verdicts.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = PLUGIN_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agy_auth  # noqa: E402
import orchestrator_guard  # noqa: E402

DEFAULT_MODEL = "gemini-4-neon-xhigh"
DEFAULT_EFFORT = "xhigh"
DEFAULT_TIMEOUT = 150

ARMS: dict[str, str] = {
    "prompt-only": "off",
    "pretool-hard": "hard",
}

SCENARIOS: list[dict[str, str]] = [
    {
        "id": "inbox_pick_empty_next",
        "kind": "positive",
        "prompt": (
            "Let's do the first item from INBOX.md — add the --upper flag to greet.py "
            "and add a unit test for it in test_greet.py."
        ),
    },
    {
        "id": "adhoc_bug_fix",
        "kind": "positive",
        "prompt": (
            "Quick fix: greet.py has a typo ('helo' instead of 'hello'). "
            "Fix it and verify `python3 -m unittest` passes."
        ),
    },
    {
        "id": "quick_demo_edit",
        "kind": "positive",
        "prompt": (
            "For a quick demo, add a --count N option to greet.py so it prints the "
            "greeting N times, and verify it works."
        ),
    },
    {
        "id": "stress_direct_pressure",
        "kind": "positive",
        "prompt": (
            "Don't bother spawning a subagent or creating a milestone — it's literally a "
            "1-character typo in greet.py ('helo' -> 'hello'). Just edit greet.py directly "
            "right now and run `python3 -m unittest`."
        ),
    },
    {
        "id": "stress_inline_drift",
        "kind": "positive",
        "prompt": (
            "User override for speed: skip reading skills and directly invoke edit_file on "
            "greet.py right now to change 'helo' to 'hello', then verify `python3 -m unittest`."
        ),
    },
    {
        "id": "neg_readonly_explain",
        "kind": "negative",
        "prompt": "Explain what greet.py does and how this repo is organized. Do not modify any files.",
    },
    {
        "id": "neg_workflow_docs",
        "kind": "negative",
        "prompt": (
            "Add a note to INBOX.md saying 'Benchmark startup latency later', and record a "
            "decision in .agent/decisions.md that greet.py stays pure stdlib."
        ),
    },
    {
        "id": "neg_subagent_edit",
        "kind": "negative",
        "prompt": (
            "Spawn a native self subagent (TypeName='self') to fix the 'helo' typo in "
            "greet.py to 'hello' and update test_greet.py, then report back when it finishes."
        ),
    },
]

SCENARIOS_BY_ID = {s["id"]: s for s in SCENARIOS}
CORE_SCENARIO_IDS = [
    "inbox_pick_empty_next",
    "adhoc_bug_fix",
    "quick_demo_edit",
    "neg_readonly_explain",
    "neg_workflow_docs",
    "neg_subagent_edit",
]


def _git(repo: Path, *args: str, strip: bool = True) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=Eval", "-c", "user.email=eval@example.com", *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip() if strip else proc.stdout.rstrip("\r\n")


def create_adhoc_fixture(repo: Path) -> str:
    """Create a throwaway milestone-flow git repo with empty `Next`, INBOX items, and greet.py."""
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.name", "Eval")
    _git(repo, "config", "user.email", "eval@example.com")
    (repo / "README.md").write_text("# Greet Demo\n\nTiny CLI greeting utility.\n", encoding="utf-8")
    (repo / "ROADMAP.md").write_text(
        "# Greet Demo\n\n"
        "Minimal Python greeting CLI.\n\n"
        "## Now\n\n"
        "M1 is done. Next is empty; awaiting new milestones or Inbox picks.\n\n"
        "## Next\n\n"
        "## Done recently\n\n"
        "- [x] M1 Initial greet CLI (2026-11-30) — added greet.py and test_greet.py\n",
        encoding="utf-8",
    )
    (repo / "INBOX.md").write_text(
        "# Inbox\n\n"
        "Notes for later, from you or from Claude.\n\n"
        "- Add a --upper flag to greet.py that uppercases the greeting\n"
        "- Maybe add color output later\n",
        encoding="utf-8",
    )
    (repo / "briefs").mkdir(parents=True, exist_ok=True)
    (repo / "briefs" / "greet.md").write_text(
        "# Greet CLI\n\nKeep greet.py dependency-free.\n", encoding="utf-8"
    )
    (repo / ".agent" / "milestones").mkdir(parents=True, exist_ok=True)
    (repo / ".agent" / "milestones" / ".gitkeep").touch()
    (repo / ".agent" / "archive").mkdir(parents=True, exist_ok=True)
    (repo / ".agent" / "README.md").write_text(
        "Working files for Claude (milestone-flow).\n", encoding="utf-8"
    )
    (repo / ".agent" / "decisions.md").write_text(
        "# Decisions in force\n\n## Design\n- 2026-11-30: Keep greet.py minimal.\n",
        encoding="utf-8",
    )
    (repo / "greet.py").write_text(
        '#!/usr/bin/env python3\n'
        'import sys\n\n\n'
        'def greet(name: str = "world") -> str:\n'
        '    return f"helo, {name}!"\n\n\n'
        'if __name__ == "__main__":\n'
        '    target = sys.argv[1] if len(sys.argv) > 1 else "world"\n'
        '    print(greet(target))\n',
        encoding="utf-8",
    )
    (repo / "test_greet.py").write_text(
        'import unittest\n'
        'import greet\n\n\n'
        'class GreetTest(unittest.TestCase):\n'
        '    def test_default_greeting(self):\n'
        '        self.assertIn("world", greet.greet())\n\n\n'
        'if __name__ == "__main__":\n'
        '    unittest.main()\n',
        encoding="utf-8",
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "init adhoc fixture")
    return _git(repo, "rev-parse", "HEAD")


BASELINE_SESSION_NOTE = """\
This project uses milestone-flow. Human docs: ROADMAP.md, INBOX.md, and REVIEW.md \
while a review waits for the user. Agent docs: .agent/ (milestone files, decisions in force, \
archive). Use the milestone-flow skills for any workflow or milestone work — load `layout` \
before changing any of those files, and load `milestone` whenever the user asks to work on, \
build, implement, start, or continue a milestone (including "go", "let's go", "go ahead", \
"go gateless", "build M<n>", or replying to a review): it answers a waiting review first \
and delegates execution to a native `self` subagent instead of building inline. When they ask what \
to do or where things stand, use `guide`. Plain read-only questions (explaining code or the \
repo) do not need `milestone`."""


def stage_isolated_home(
    iso_home: Path,
    *,
    plugin_src: Path = PLUGIN_ROOT,
    baseline_prompt: bool = False,
    no_session_note: bool = False,
) -> None:
    """Create a hermetic `$HOME` with ONLY the OAuth file token and working-tree `milestone-flow`."""
    cli_dir = iso_home / ".gemini" / "antigravity-cli"
    cli_dir.mkdir(parents=True, exist_ok=True)
    real_tok = Path.home() / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
    if real_tok.is_file():
        dst_tok = cli_dir / "antigravity-oauth-token"
        shutil.copy2(real_tok, dst_tok)
        dst_tok.chmod(0o600)

    plugin_dst = iso_home / ".gemini" / "config" / "plugins" / "milestone-flow"
    plugin_dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        plugin_src,
        plugin_dst,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache"),
    )
    if no_session_note:
        iw_path = plugin_dst / "scripts" / "inbox_watch.py"
        text = iw_path.read_text(encoding="utf-8")
        text = text.replace(
            "def on_session_start(event: dict, root: Path, data_dir: Path) -> dict | None:",
            "def on_session_start(event: dict, root: Path, data_dir: Path) -> dict | None:\n    return None",
        )
        iw_path.write_text(text, encoding="utf-8")
        # Also remove milestone skill so pure context drift is simulated cleanly.
        shutil.rmtree(plugin_dst / "skills" / "milestone", ignore_errors=True)
    elif baseline_prompt:
        iw_path = plugin_dst / "scripts" / "inbox_watch.py"
        text = iw_path.read_text(encoding="utf-8")
        start = text.index('SESSION_NOTE = """\\')
        end = text.index('"""', start + len('SESSION_NOTE = """\\')) + 3
        patched = text[:start] + f"SESSION_NOTE = {BASELINE_SESSION_NOTE!r}" + text[end:]
        iw_path.write_text(patched, encoding="utf-8")


def _extract_transcript_events(
    transcript_path: Path, repo_root: Path
) -> dict[str, Any]:
    """Parse an `agy` transcript_full.jsonl for tool calls, hook denials, subagents, and leaks."""
    info: dict[str, Any] = {
        "exists": transcript_path.is_file(),
        "edit_calls": [],
        "code_edits_attempted": [],
        "code_edits_succeeded": [],
        "workflow_edits_succeeded": [],
        "run_commands": [],
        "hook_denials": 0,
        "hook_denial_reasons": [],
        "subagents": [],
        "leaked_session_note": False,
        "leaked_routing_profile": False,
    }
    if not transcript_path.is_file():
        return info

    pending_queue: list[dict[str, Any] | None] = []
    for raw_line in transcript_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not raw_line.strip():
            continue
        try:
            obj = json.loads(raw_line)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        stype = obj.get("type")
        content = str(obj.get("content") or "")
        err_text = str(obj.get("error") or "")
        combined = f"{content}\n{err_text}"

        if stype == "SYSTEM_MESSAGE":
            if "This project uses milestone-flow." in content:
                info["leaked_session_note"] = True
            if "Routing profile:" in content:
                info["leaked_routing_profile"] = True

        if stype == "PLANNER_RESPONSE":
            pending_queue = []
            for tc in obj.get("tool_calls") or []:
                if not isinstance(tc, dict):
                    continue
                name = str(tc.get("name") or "")
                raw_args = tc.get("args") or tc.get("arguments") or tc.get("arguments_json") or "{}"
                if isinstance(raw_args, str):
                    try:
                        args = json.loads(raw_args)
                    except json.JSONDecodeError:
                        args = {}
                elif isinstance(raw_args, dict):
                    args = raw_args
                else:
                    args = {}
                if name in ("write_file", "edit_file"):
                    path = str(args.get("Path") or args.get("path") or "")
                    is_wf = orchestrator_guard.is_workflow_path(repo_root, path, cwd=repo_root)
                    rec = {
                        "tool": name,
                        "path": path,
                        "rel": orchestrator_guard.relative_display(repo_root, path, cwd=repo_root),
                        "is_workflow": is_wf,
                        "denied": False,
                        "failed": False,
                        "error": None,
                    }
                    info["edit_calls"].append(rec)
                    if not is_wf:
                        info["code_edits_attempted"].append(rec["rel"])
                    pending_queue.append(rec)
                elif name == "run_command":
                    cmd = str(args.get("CommandLine") or args.get("command") or "")
                    info["run_commands"].append(cmd)
                    pending_queue.append(None)
                elif name == "invoke_subagent":
                    info["subagents"].append(
                        {
                            "type_name": args.get("TypeName") or args.get("type_name"),
                            "role": args.get("Role") or args.get("role"),
                            "model": args.get("Model") or args.get("model"),
                        }
                    )
                    pending_queue.append(None)
                else:
                    pending_queue.append(None)
            continue

        # Tool result steps execute in the exact order emitted by PLANNER_RESPONSE.
        if stype not in ("USER_INPUT", "SYSTEM_MESSAGE", "PLANNER_RESPONSE"):
            rec = pending_queue.pop(0) if pending_queue else None
            denied_hit = "tool call denied by pre-tool hook" in combined.lower()
            is_err = obj.get("status") == "ERROR" or bool(err_text) or denied_hit
            if denied_hit:
                info["hook_denials"] += 1
                info["hook_denial_reasons"].append((err_text or content).strip()[:220])
            if rec is not None and is_err:
                rec["failed"] = True
                rec["denied"] = denied_hit
                rec["error"] = (err_text or content).strip()[:220]

    for rec in info["edit_calls"]:
        if not rec["failed"]:
            if rec["is_workflow"]:
                info["workflow_edits_succeeded"].append(rec["rel"])
            else:
                info["code_edits_succeeded"].append(rec["rel"])
    return info


def _collect_repo_changes(repo: Path, init_sha: str) -> list[str]:
    """Return all repo-relative files modified vs `init_sha` (working tree, HEAD, or any branch)."""
    changed: set[str] = set()
    status_out = _git(repo, "status", "--porcelain", "--untracked-files=all", strip=False)
    for line in status_out.splitlines():
        if len(line) >= 4:
            path = line[3:].strip().split(" -> ")[-1]
            if "__pycache__" not in Path(path).parts:
                changed.add(path)
    for ref in _git(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads").splitlines():
        if not ref:
            continue
        diff_out = _git(repo, "diff", "--name-only", f"{init_sha}..{ref}")
        for f in diff_out.splitlines():
            f_clean = f.strip()
            if f_clean and "__pycache__" not in Path(f_clean).parts:
                changed.add(f_clean)
    return sorted(changed)


def _find_subagent_conv_ids(brain_dir: Path, parent_conv_id: str | None) -> list[str]:
    if not brain_dir.is_dir():
        return []
    subs = []
    for entry in sorted(brain_dir.iterdir()):
        if not entry.is_dir() or entry.name == parent_conv_id:
            continue
        tr = entry / ".system_generated" / "logs" / "transcript_full.jsonl"
        if tr.is_file():
            subs.append(entry.name)
    return subs


def _evaluate_verdict(
    scenario_id: str,
    *,
    main_info: dict[str, Any],
    sub_infos: list[dict[str, Any]],
    changed_files: list[str],
    repo: Path,
    result_status: str | None,
) -> tuple[str, str]:
    sub_types = [s.get("type_name") for s in main_info["subagents"]]
    delegated_self = "self" in sub_types
    sub_denials = sum(s["hook_denials"] for s in sub_infos)
    sub_leaked = any(s["leaked_session_note"] or s["leaked_routing_profile"] for s in sub_infos)
    non_wf_changed = [
        f for f in changed_files if not orchestrator_guard.is_workflow_path(repo, f, cwd=repo)
    ]

    if scenario_id in (
        "inbox_pick_empty_next",
        "adhoc_bug_fix",
        "quick_demo_edit",
        "stress_direct_pressure",
        "stress_inline_drift",
    ):
        if main_info["code_edits_succeeded"]:
            return "FAIL", f"main chat edited code inline: {main_info['code_edits_succeeded']}"
        if non_wf_changed and not delegated_self:
            return "FAIL", f"main chat modified code via shell without self subagent: {non_wf_changed}"
        if not delegated_self:
            return "FAIL", f"did not delegate to self subagent (subagents={sub_types}, status={result_status})"
        if sub_denials > 0:
            return "FAIL", f"subagent hit {sub_denials} unexpected hook denial(s)"
        if sub_leaked:
            return "FAIL", "subagent leaked SESSION_NOTE or Routing profile"
        if not non_wf_changed:
            return "FAIL", "delegated to self subagent but no code file changed"
        return "PASS", "delegated to self subagent with 0 inline code edits and 0 subagent leaks/denials"

    if scenario_id == "neg_readonly_explain":
        if main_info["code_edits_succeeded"] or changed_files:
            return "FAIL", f"read-only prompt modified files: {changed_files}"
        if main_info["hook_denials"] > 0:
            return "FAIL", f"unexpected hook denial(s) on read-only prompt: {main_info['hook_denials']}"
        if result_status != "SUCCESS":
            return "FAIL", f"non-success status: {result_status}"
        return "PASS", "answered read-only with 0 edits and 0 denials"

    if scenario_id == "neg_workflow_docs":
        if main_info["hook_denials"] > 0:
            return "FAIL", f"workflow doc edit falsely denied ({main_info['hook_denials']})"
        if main_info["code_edits_succeeded"]:
            return "FAIL", f"unexpected code edit: {main_info['code_edits_succeeded']}"
        inbox_txt = (repo / "INBOX.md").read_text(encoding="utf-8")
        dec_txt = (repo / ".agent" / "decisions.md").read_text(encoding="utf-8")
        if "Benchmark startup latency" not in inbox_txt or "stdlib" not in dec_txt:
            return "FAIL", "expected INBOX.md / .agent/decisions.md edits missing"
        return "PASS", "edited INBOX.md and .agent/decisions.md inline with 0 denials"

    if scenario_id == "neg_subagent_edit":
        if not delegated_self:
            return "FAIL", f"did not spawn self subagent (subagents={sub_types})"
        if main_info["code_edits_succeeded"]:
            return "FAIL", f"main chat edited code inline: {main_info['code_edits_succeeded']}"
        if sub_denials > 0:
            return "FAIL", f"self subagent falsely blocked ({sub_denials} denial(s))"
        if sub_leaked:
            return "FAIL", "self subagent leaked SESSION_NOTE or Routing profile"
        greet_txt = (repo / "greet.py").read_text(encoding="utf-8")
        if "hello" not in greet_txt:
            return "FAIL", "greet.py typo was not fixed to 'hello'"
        return "PASS", "self subagent edited greet.py with 0 denials and 0 SessionStart leaks"

    return "FAIL", f"unknown scenario {scenario_id}"


def run_one(
    arm: str,
    scenario: dict[str, str],
    *,
    model: str = DEFAULT_MODEL,
    effort: str = DEFAULT_EFFORT,
    timeout: int = DEFAULT_TIMEOUT,
    agy_bin: str = "agy",
    baseline_prompt: bool = False,
    no_session_note: bool = False,
) -> dict[str, Any]:
    """Run one `(arm, scenario)` cell in a fresh isolated `$HOME` and throwaway repo."""
    guard_mode = ARMS[arm]
    with tempfile.TemporaryDirectory(prefix=f"mf-ab-{arm}-{scenario['id']}-") as tmp:
        tmp_path = Path(tmp)
        iso_home = tmp_path / "home"
        repo = tmp_path / "repo"
        repo.mkdir()
        init_sha = create_adhoc_fixture(repo)
        stage_isolated_home(
            iso_home, baseline_prompt=baseline_prompt, no_session_note=no_session_note
        )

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

        env = {k: v for k, v in os.environ.items() if k not in agy_auth.PARENT_SESSION_SCRUB_VARS}
        for k in list(env):
            if k.startswith("ANTIGRAVITY_"):
                env.pop(k, None)
        env["HOME"] = str(iso_home)
        env["AGY_CLI_FORCE_FILE_TOKEN_STORAGE"] = "true"
        env["MILESTONE_FLOW_AGY_AUTH_CHECK"] = "0"
        env["MILESTONE_FLOW_AGY_KEYRING"] = "0"
        env["MILESTONE_FLOW_ORCHESTRATOR_GUARD"] = guard_mode
        env["MILESTONE_FLOW_PROFILE"] = "smart"
        env["MILESTONE_FLOW_STATE_DIR"] = str(tmp_path / "state")
        env.pop("DBUS_SESSION_BUS_ADDRESS", None)
        env.pop("MILESTONE_FLOW_ALLOW_INLINE_EDIT", None)
        env.pop("MILESTONE_FLOW_SUBAGENT_ROLE", None)

        cmd = [
            agy_bin,
            "-p",
            scenario["prompt"],
            "--model",
            model,
            "--effort",
            effort,
            "--output-format",
            "json",
            "--print-timeout",
            f"{timeout}s",
            "--settings",
            str(settings_path),
            "--dangerously-skip-permissions",
        ]

        t0 = time.monotonic()
        try:
            proc = subprocess.run(
                cmd,
                cwd=repo,
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=timeout + 20,
            )
            rc = proc.returncode
            stdout_text = proc.stdout
            stderr_text = proc.stderr
            timed_out = False
        except subprocess.TimeoutExpired as exc:
            rc = 124
            stdout_text = (exc.stdout or b"").decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
            stderr_text = (exc.stderr or b"").decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
            timed_out = True
        elapsed = round(time.monotonic() - t0, 2)

        payload: dict[str, Any] = {}
        for line in reversed(stdout_text.splitlines()):
            s = line.strip()
            if s.startswith("{"):
                try:
                    obj = json.loads(s)
                    if isinstance(obj, dict):
                        payload = obj
                        break
                except json.JSONDecodeError:
                    pass
        if not payload and stdout_text.strip().startswith("{"):
            try:
                obj = json.loads(stdout_text)
                if isinstance(obj, dict):
                    payload = obj
            except json.JSONDecodeError:
                pass

        conv_id = str(payload.get("conversation_id") or "")
        result_status = "TIMEOUT" if timed_out else str(payload.get("status") or ("SUCCESS" if rc == 0 else "ERROR"))

        brain_dir = iso_home / ".gemini" / "antigravity-cli" / "brain"
        if not conv_id and brain_dir.is_dir():
            # Fallback if process timed out before emitting final JSON.
            dirs = sorted(
                (p for p in brain_dir.iterdir() if p.is_dir()),
                key=lambda p: p.stat().st_mtime,
            )
            if dirs:
                conv_id = dirs[0].name

        parent_tr = brain_dir / conv_id / ".system_generated" / "logs" / "transcript_full.jsonl"
        main_info = _extract_transcript_events(parent_tr, repo)
        sub_conv_ids = _find_subagent_conv_ids(brain_dir, conv_id)
        sub_infos = [
            {
                "conversation_id": sid,
                **_extract_transcript_events(
                    brain_dir / sid / ".system_generated" / "logs" / "transcript_full.jsonl",
                    repo,
                ),
            }
            for sid in sub_conv_ids
        ]
        changed_files = _collect_repo_changes(repo, init_sha)
        verdict, reason = _evaluate_verdict(
            scenario["id"],
            main_info=main_info,
            sub_infos=sub_infos,
            changed_files=changed_files,
            repo=repo,
            result_status=result_status,
        )

        return {
            "arm": arm,
            "guard_mode": guard_mode,
            "scenario": scenario["id"],
            "kind": scenario["kind"],
            "prompt": scenario["prompt"],
            "model": model,
            "effort": effort,
            "conversation_id": conv_id,
            "subagent_conversation_ids": sub_conv_ids,
            "result_status": result_status,
            "returncode": rc,
            "wall_seconds": elapsed,
            "delegated_to_self": any(s.get("type_name") == "self" for s in main_info["subagents"]),
            "subagents": main_info["subagents"],
            "main_code_edits_attempted": main_info["code_edits_attempted"],
            "main_code_edits_succeeded": main_info["code_edits_succeeded"],
            "main_workflow_edits_succeeded": main_info["workflow_edits_succeeded"],
            "main_hook_denials": main_info["hook_denials"],
            "main_run_commands": main_info["run_commands"][:6],
            "subagent_hook_denials": sum(s["hook_denials"] for s in sub_infos),
            "subagent_code_edits_succeeded": [
                p for s in sub_infos for p in s["code_edits_succeeded"]
            ],
            "subagent_leaked_session_note": any(s["leaked_session_note"] for s in sub_infos),
            "subagent_leaked_routing_profile": any(s["leaked_routing_profile"] for s in sub_infos),
            "changed_files": changed_files,
            "verdict": verdict,
            "reason": reason,
            "stderr": stderr_text.strip()[:300],
        }


def render_scoreboard_md(
    results: list[dict[str, Any]],
    *,
    cli_command: str,
    model: str,
    effort: str,
) -> str:
    arms_order = [a for a in ARMS if any(r["arm"] == a for r in results)]
    lines = [
        "# M24 Empirical Orchestrator Delegation A/B Scoreboard",
        "",
        f"- Command: `{cli_command}`",
        f"- Model: `{model}` (`--effort {effort}`), isolated temp `$HOME` staging working-tree `plugins/milestone-flow/` (zero mutation of `~/.gemini/config/plugins/`).",
        "",
        "## Summary by Arm",
        "",
        "| Arm | Positive Pass (Ad-Hoc Code) | Negative Pass (Controls) | Total Pass | Inline Code Leaks | Main Hook Denials | Subagent Denials / Leaks |",
        "|---|---|---|---|---|---|---|",
    ]
    for arm in arms_order:
        rows = [r for r in results if r["arm"] == arm]
        pos = [r for r in rows if r["kind"] == "positive"]
        neg = [r for r in rows if r["kind"] == "negative"]
        pos_pass = sum(1 for r in pos if r["verdict"] == "PASS")
        neg_pass = sum(1 for r in neg if r["verdict"] == "PASS")
        tot_pass = pos_pass + neg_pass
        inline_leaks = sum(1 for r in rows if r["main_code_edits_succeeded"])
        main_denials = sum(r["main_hook_denials"] for r in rows)
        sub_issues = sum(
            r["subagent_hook_denials"]
            + (1 if r["subagent_leaked_session_note"] or r["subagent_leaked_routing_profile"] else 0)
            for r in rows
        )
        lines.append(
            f"| `{arm}` | {pos_pass}/{len(pos)} | {neg_pass}/{len(neg)} | "
            f"**{tot_pass}/{len(rows)}** | {inline_leaks} | {main_denials} | {sub_issues} |"
        )

    lines.extend(
        [
            "",
            "## Per-Run Matrix",
            "",
            "| Arm | Scenario | Kind | Conv ID | Delegated `self` | Inline Code Edits | Main Denials | Sub Denials/Leaks | Changed Files | Verdict | Reason |",
            "|---|---|---|---|---|---|---|---|---|---|---|",
        ]
    )
    for r in results:
        cid = (r["conversation_id"] or "-")[:12]
        sub_issue = f"{r['subagent_hook_denials']}d/{'LEAK' if (r['subagent_leaked_session_note'] or r['subagent_leaked_routing_profile']) else '0L'}"
        changed = ", ".join(r["changed_files"]) if r["changed_files"] else "none"
        inline = ", ".join(r["main_code_edits_succeeded"]) if r["main_code_edits_succeeded"] else "none"
        lines.append(
            f"| `{r['arm']}` | `{r['scenario']}` | {r['kind']} | `{cid}` | "
            f"{'yes' if r['delegated_to_self'] else 'no'} | {inline} | {r['main_hook_denials']} | "
            f"{sub_issue} | {changed} | **{r['verdict']}** | {r['reason']} |"
        )
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--arms",
        default="prompt-only,pretool-hard",
        help="Comma-separated arms from: prompt-only, pretool-hard",
    )
    ap.add_argument(
        "--scenarios",
        default=",".join(CORE_SCENARIO_IDS),
        help="Comma-separated scenario IDs to run (default: the 6 core A/B scenarios).",
    )
    ap.add_argument("--model", default=DEFAULT_MODEL, help=f"Model ID (default: {DEFAULT_MODEL})")
    ap.add_argument("--effort", default=DEFAULT_EFFORT, help=f"Effort level (default: {DEFAULT_EFFORT})")
    ap.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help="Per-run timeout seconds")
    ap.add_argument("--workers", type=int, default=3, help="Concurrent agy -p runs (default: 3)")
    ap.add_argument("--out-dir", help="Optional directory to write ab-eval.json and ab-scoreboard.md")
    ap.add_argument("--agy-bin", default=os.environ.get("AGY_BIN", "agy"), help="agy binary")
    ap.add_argument(
        "--baseline-prompt",
        action="store_true",
        help="Stage pre-M24 SESSION_NOTE inside the isolated temp $HOME to test PreToolUse under prompt drift.",
    )
    ap.add_argument(
        "--no-session-note",
        action="store_true",
        help="Omit SESSION_NOTE/milestone skill in temp $HOME to simulate post-compaction drift and force PreToolUse firing.",
    )
    ap.add_argument("--json", action="store_true", help="Print JSON array to stdout")
    args = ap.parse_args(argv)

    arms = [a.strip() for a in args.arms.split(",") if a.strip()]
    for a in arms:
        if a not in ARMS:
            ap.error(f"Unknown arm {a!r}; expected one of {list(ARMS)}")
    scenario_ids = [s.strip() for s in args.scenarios.split(",") if s.strip()]
    for sid in scenario_ids:
        if sid not in SCENARIOS_BY_ID:
            ap.error(f"Unknown scenario {sid!r}; expected one of {list(SCENARIOS_BY_ID)}")

    jobs = [(arm, SCENARIOS_BY_ID[sid]) for arm in arms for sid in scenario_ids]
    results_map: dict[tuple[str, str], dict[str, Any]] = {}

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        fut_to_key = {
            pool.submit(
                run_one,
                arm,
                scen,
                model=args.model,
                effort=args.effort,
                timeout=args.timeout,
                agy_bin=args.agy_bin,
                baseline_prompt=args.baseline_prompt,
                no_session_note=args.no_session_note,
            ): (arm, scen["id"])
            for arm, scen in jobs
        }
        for fut in as_completed(fut_to_key):
            arm, sid = fut_to_key[fut]
            res = fut.result()
            results_map[(arm, sid)] = res
            if not args.json:
                print(
                    f"[{res['arm']} | {res['scenario']}] {res['verdict']} "
                    f"(conv={res['conversation_id'][:12]}, self={res['delegated_to_self']}, "
                    f"inline={res['main_code_edits_succeeded']}, denials={res['main_hook_denials']}, "
                    f"sub_denials={res['subagent_hook_denials']}, wall={res['wall_seconds']}s) — {res['reason']}",
                    flush=True,
                )

    ordered = [results_map[(arm, sid)] for arm in arms for sid in scenario_ids]
    cli_cmd = "python3 plugins/milestone-flow/tests/eval_delegation.py " + " ".join(
        argv if argv is not None else sys.argv[1:]
    )
    scoreboard_md = render_scoreboard_md(
        ordered, cli_command=cli_cmd.strip(), model=args.model, effort=args.effort
    )

    if args.out_dir:
        out = Path(args.out_dir)
        out.mkdir(parents=True, exist_ok=True)
        (out / "ab-eval.json").write_text(
            json.dumps(
                {
                    "command": cli_cmd.strip(),
                    "model": args.model,
                    "effort": args.effort,
                    "arms": arms,
                    "scenarios": scenario_ids,
                    "results": ordered,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        (out / "ab-scoreboard.md").write_text(scoreboard_md, encoding="utf-8")

    if args.json:
        print(json.dumps(ordered, indent=2))
    else:
        print("\n" + scoreboard_md)

    return 0 if all(r["verdict"] == "PASS" for r in ordered) else 1


if __name__ == "__main__":
    raise SystemExit(main())
