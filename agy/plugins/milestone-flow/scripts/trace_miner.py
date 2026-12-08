#!/usr/bin/env python3
"""Offline RRSI / Meta-Harness trajectory miner for agy/toolkit.

Reads local transcripts (`brain/*/.system_generated/logs/transcript.jsonl`),
`conversation_summaries.db` (strictly read-only temp copy), and local git repo
histories (`git --no-optional-locks`) with zero LLM calls and zero mutations to
`~/.gemini/` or any repository.

Mines four recurring failure families:
1. `>=3` consecutive non-zero `run_command` fail streaks
2. Repeated `edit_file` target-match misses
3. Truncated command output & KV-cache / runaway context sinks
4. Post-merge `fix:` diffs across local repos

Emits deduplicated, regularized (`--min-occurrences`, `--max-proposals`),
check-backed `skill_queue.py` draft proposals with `SIM` edit rationales.
Default mode is dry-run preview (Markdown or `--json`); `--stage` appends only
pending entries into `skill_queue.py` (never auto-editing skills, rules, or hooks;
promotion stays strictly human-gated inside `agy/toolkit`).

Python standard library only.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
import datetime as dt
import json
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import command_guard  # noqa: E402
import hook_utils  # noqa: E402
import skill_queue  # noqa: E402
import telemetry  # noqa: E402

DEFAULT_MIN_OCCURRENCES = 2
DEFAULT_MAX_PROPOSALS = 5
MAX_FACT_LEN = 220

CMD_FAMILIES: tuple[tuple[str, set[str]], ...] = (
    ("fleet", {"ssh", "scp", "rsync", "sftp", "heavy", "nvidia-smi"}),
    ("git", {"git"}),
    ("pytest", {"pytest"}),
    ("python", {"python", "python3", "uv", "pip", "pip3"}),
    ("node", {"node", "npm", "npx", "pnpm", "yarn", "bun", "tsc"}),
    ("build", {"make", "cmake", "cargo", "go", "ninja"}),
    ("http", {"curl", "wget"}),
    ("container", {"docker", "podman"}),
)

ERROR_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("module_not_found", re.compile(r"ModuleNotFoundError|ImportError|Cannot find module", re.I)),
    ("command_not_found", re.compile(r"command not found|No such executable|not recognized", re.I)),
    ("file_not_found", re.compile(r"No such file or directory|FileNotFoundError|ENOENT", re.I)),
    ("permission_denied", re.compile(r"Permission denied|EACCES|Operation not permitted", re.I)),
    ("connection_error", re.compile(r"Connection refused|timed out|Could not resolve host|ECONNREFUSED", re.I)),
    ("syntax_or_type", re.compile(r"SyntaxError|TypeError|NameError|AttributeError|error TS\d+", re.I)),
    ("test_failure", re.compile(r"FAILED|AssertionError|FAIL:|Test failed", re.I)),
    ("git_state", re.compile(r"not a git repository|merge conflict|untracked working tree|Your local changes", re.I)),
)

UI_EXTS = {".tsx", ".jsx", ".css", ".scss", ".html", ".vue", ".svelte", ".svg"}
UI_HINT_RE = re.compile(r"\b(?:ui|css|layout|overflow|mobile|viewport|svg|chart|modal|button|theme|dark|contrast)\b", re.I)
LIVE_ENV_HINT_RE = re.compile(
    r"\b(?:api|auth|oauth|token|timeout|port|env|ssh|url|http|https|sqlite|db|wal|path|socket|stream|sse|mcp|daemon)\b",
    re.I,
)


@dataclass(frozen=True)
class Proposal:
    signature: str
    category: str
    skill: str
    kind: str
    label: str
    fact: str
    check: str
    rationale: str
    evidence: str
    occurrences: int
    repos: tuple[str, ...]
    severity: int
    already_queued: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "signature": self.signature,
            "category": self.category,
            "skill": self.skill,
            "kind": self.kind,
            "label": self.label,
            "fact": self.fact,
            "check": self.check,
            "rationale": self.rationale,
            "evidence": self.evidence,
            "occurrences": self.occurrences,
            "repos": list(self.repos),
            "severity": self.severity,
            "already_queued": self.already_queued,
        }


def _classify_cmd_family(cmd: str) -> str:
    segs = command_guard.parse_segments(cmd)
    for seg in segs:
        if seg.exe == "cd":
            continue
        for fam, exes in CMD_FAMILIES:
            if seg.exe in exes:
                if fam == "python" and any("unittest" in a or "pytest" in a for a in seg.args):
                    return "pytest"
                return fam
        return seg.exe[:24] or "shell"
    return "shell"


def _classify_error_kind(text: str) -> str:
    for kind, pat in ERROR_PATTERNS:
        if pat.search(text):
            return kind
    return "nonzero_exit"


def _skill_for_cmd_family(family: str) -> str:
    if family == "fleet":
        return "fleet"
    if family == "git":
        return "milestone"
    return "preferences"


def _truncate_fact(text: str) -> str:
    cleaned = " ".join(text.split())
    if len(cleaned) <= MAX_FACT_LEN:
        return cleaned
    return cleaned[: MAX_FACT_LEN - 1].rstrip() + "…"


def _mine_transcript(transcript_path: Path, cid: str, repo_name: str) -> dict[str, Any]:
    """Extract failure trajectories from one `transcript.jsonl`."""
    streaks: list[dict[str, Any]] = []
    edit_misses: list[dict[str, Any]] = []
    trunc_cmds: list[str] = []
    unbounded_reads = 0
    kv_drops = 0
    kv_drop_uncached = 0
    peak_tokens = 0
    max_step = 0

    pending_tools: list[tuple[str, dict[str, Any]]] = []
    recent_reads: set[str] = set()
    cur_streak_cmds: list[tuple[str, str]] = []
    prev_total = 0
    prev_cache_read = 0
    planner_steps = 0
    saw_checkpoint = False

    def flush_streak() -> None:
        nonlocal cur_streak_cmds
        if len(cur_streak_cmds) >= telemetry.COMMAND_FAIL_STREAK_MIN:
            fams = Counter(f for f, _ in cur_streak_cmds)
            errs = Counter(e for _, e in cur_streak_cmds)
            streaks.append(
                {
                    "cid": cid[:8],
                    "repo": repo_name,
                    "length": len(cur_streak_cmds),
                    "family": fams.most_common(1)[0][0],
                    "error_kind": errs.most_common(1)[0][0],
                }
            )
        cur_streak_cmds = []

    try:
        fh = transcript_path.open("r", encoding="utf-8", errors="replace")
    except OSError:
        return {}

    with fh:
        for raw in fh:
            if not raw.strip():
                continue
            try:
                obj = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not isinstance(obj, dict):
                continue

            si = obj.get("step_index")
            if isinstance(si, int) and si > max_step:
                max_step = si

            etype = str(obj.get("type") or "")
            content = str(obj.get("content") or "")
            status = str(obj.get("status") or "")
            err = str(obj.get("error") or "")

            if etype == "CHECKPOINT":
                saw_checkpoint = True
            elif etype == "PLANNER_RESPONSE":
                inp = int(obj.get("input_tokens") or 0)
                cr = int(obj.get("cache_read_tokens") or 0)
                tot = inp + cr
                if tot > 0:
                    if planner_steps > 0 and prev_total >= telemetry.KV_DROP_MIN_PREV_TOKENS:
                        if (
                            saw_checkpoint
                            or (cr == 0 and inp >= telemetry.KV_DROP_MIN_UNCACHED)
                            or (prev_cache_read > 0 and cr < 0.5 * prev_cache_read and inp >= telemetry.KV_DROP_MIN_UNCACHED)
                        ):
                            kv_drops += 1
                            kv_drop_uncached += inp
                    planner_steps += 1
                    if tot > peak_tokens:
                        peak_tokens = tot
                    prev_total = tot
                    prev_cache_read = cr
                    saw_checkpoint = False

                pending_tools = []
                for tc in obj.get("tool_calls") or []:
                    if not isinstance(tc, dict):
                        continue
                    tname = str(tc.get("name") or "")
                    targs = tc.get("args") if isinstance(tc.get("args"), dict) else {}
                    pending_tools.append((tname, targs))
                    if tname == "read_file":
                        p = hook_utils.decode_tool_arg(targs.get("Path") or targs.get("path"))
                        if isinstance(p, str) and p:
                            recent_reads.add(Path(p).name)
                        if targs.get("StartLine") is None and targs.get("EndLine") is None:
                            unbounded_reads += 1

            elif etype == "GENERIC":
                tname, targs = pending_tools.pop(0) if pending_tools else ("", {})
                if tname == "run_command":
                    cmd_raw = hook_utils.decode_tool_arg(targs.get("CommandLine") or targs.get("command"))
                    cmd_str = cmd_raw if isinstance(cmd_raw, str) else ""
                    fam = _classify_cmd_family(cmd_str)
                    if telemetry.TRUNCATED_OUTPUT_RE.search(content):
                        trunc_cmds.append(fam)
                    code = telemetry._extract_command_exit_code(content, status)
                    if code is not None and code != 0:
                        cur_streak_cmds.append((fam, _classify_error_kind(f"{err}\n{content}")))
                    else:
                        flush_streak()
                elif tname == "edit_file":
                    combined = f"{err}\n{content}"
                    if status == "ERROR" or telemetry.EDIT_MISS_RE.search(combined):
                        p = hook_utils.decode_tool_arg(targs.get("Path") or targs.get("path"))
                        fname = Path(p).name if isinstance(p, str) and p else ""
                        if "multiple occurrences" in combined.lower():
                            kind = "ambiguous_target"
                        elif fname and fname not in recent_reads:
                            kind = "unread_target"
                        else:
                            kind = "stale_target"
                        edit_misses.append({"cid": cid[:8], "repo": repo_name, "kind": kind, "file": fname})
                        # Clear read cache on failed edit so subsequent stale attempts stay visible.
                        recent_reads.discard(fname)
                    else:
                        p = hook_utils.decode_tool_arg(targs.get("Path") or targs.get("path"))
                        if isinstance(p, str) and p:
                            recent_reads.discard(Path(p).name)

    flush_streak()
    return {
        "cid": cid[:8],
        "repo": repo_name,
        "streaks": streaks,
        "edit_misses": edit_misses,
        "trunc_cmds": trunc_cmds,
        "unbounded_reads": unbounded_reads,
        "kv_drops": kv_drops,
        "kv_drop_uncached": kv_drop_uncached,
        "peak_tokens": peak_tokens,
        "max_step": max_step,
    }


def _classify_fix_commit(subject: str, files: list[str]) -> tuple[str, str, str, str]:
    """Return `(category, skill, fact, check)` for a post-merge `fix:` commit."""
    exts = {Path(f).suffix.lower() for f in files}
    if any(
        f.endswith("SKILL.md") or f.endswith("hooks.json") or "/agents/" in f or f.startswith("plugins/")
        for f in files
    ):
        return (
            "hooks_and_skills",
            "milestone",
            "Verify hook/skill/plugin edits with strict plugin validation and an isolated-$HOME live probe before merge",
            "Run `agy plugin validate --strict` and an isolated temp-`$HOME` hook allow/deny probe covering the changed path",
        )
    if exts & UI_EXTS or UI_HINT_RE.search(subject):
        return (
            "ui_frontend",
            "preferences",
            "Capture real Playwright desktop+mobile screenshots over 127.0.0.1 and pass ui_check.py before squash-merge",
            "Serve page over `http://127.0.0.1:<port>/`, run `ui_check.py` (0 defects desktop+mobile), and inspect screenshots",
        )
    if LIVE_ENV_HINT_RE.search(subject):
        return (
            "live_env_and_api",
            "milestone",
            "Run an end-to-end integration check on throwaway temp data/loopback endpoint covering real error paths before merge",
            "Execute a throwaway-data CLI/API repro covering live path, timeout, and error handling before running `suites.py`",
        )
    return (
        "logic_regression",
        "preferences",
        "Add a focused regression test reproducing the exact boundary/edge case before squash-merging",
        "Write a failing boundary test first, confirm it passes, then record the full suite via `suites.py` before merge",
    )


def _mine_post_merge_fixes(
    repos: list[Path],
    *,
    since_ts: float | None = None,
    until_ts: float | None = None,
) -> dict[str, dict[str, Any]]:
    """Cluster post-merge `fix:` diffs across git repos (strictly read-only)."""
    clusters: dict[str, dict[str, Any]] = {}
    for repo in repos:
        if not repo.is_dir():
            continue
        target_ref = telemetry.resolve_default_branch(repo)
        res = subprocess.run(
            [
                "git",
                "--no-optional-locks",
                "-C",
                str(repo),
                "log",
                "--first-parent",
                "--name-only",
                "--format=COMMIT\x1f%H\x1f%at\x1f%s",
                target_ref,
            ],
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            continue

        cur: dict[str, Any] | None = None

        def handle_commit(cm: dict[str, Any]) -> None:
            if since_ts is not None and cm["ts"] < since_ts:
                return
            if until_ts is not None and cm["ts"] >= until_ts:
                return
            if not telemetry.FIX_SUBJECT_RE.match(cm["subject"]):
                return
            cat, skill, fact, check = _classify_fix_commit(cm["subject"], cm["files"])
            slot = clusters.setdefault(
                cat,
                {"skill": skill, "fact": fact, "check": check, "items": [], "repos": set()},
            )
            slot["items"].append(f"{repo.name}@{cm['sha'][:8]} ({cm['subject'][:48]})")
            slot["repos"].add(repo.name)

        for line in res.stdout.splitlines():
            if line.startswith("COMMIT\x1f"):
                if cur is not None:
                    handle_commit(cur)
                parts = line.split("\x1f", 3)
                if len(parts) == 4:
                    try:
                        cur = {"sha": parts[1], "ts": float(parts[2]), "subject": parts[3], "files": []}
                    except ValueError:
                        cur = None
                else:
                    cur = None
            elif cur is not None and line.strip():
                cur["files"].append(line.strip())
        if cur is not None:
            handle_commit(cur)
    return clusters


def _existing_signatures(qfile: Path | None) -> set[tuple[str, str]]:
    if qfile is None or not qfile.is_file():
        return set()
    try:
        entries = skill_queue.load_entries(qfile)
    except (OSError, ValueError):
        return set()
    out: set[tuple[str, str]] = set()
    for e in entries:
        sig = str(e.get("signature") or "").strip()
        sk = str(e.get("skill") or "").strip()
        if sig and sk:
            out.add((sk, sig))
    return out


def mine_proposals(
    cli_dir: Path,
    *,
    repos: list[Path] | None = None,
    since: str | None = None,
    until: str | None = None,
    min_occurrences: int = DEFAULT_MIN_OCCURRENCES,
    max_proposals: int = DEFAULT_MAX_PROPOSALS,
    include_tmp: bool = False,
    qfile: Path | None = None,
) -> dict[str, Any]:
    """Mine recurring failure trajectories and return regularized check-backed draft proposals."""
    since_ts = telemetry.parse_timestamp(since) if since else None
    until_ts = telemetry.parse_timestamp(until) if until else None
    if since and since_ts is None:
        raise ValueError(f"invalid --since timestamp: {since!r}")
    if until and until_ts is None:
        raise ValueError(f"invalid --until timestamp: {until!r}")
    if min_occurrences < 1:
        raise ValueError("--min-occurrences must be >= 1")
    if max_proposals < 1:
        raise ValueError("--max-proposals must be >= 1")

    index = telemetry.load_conversation_index(
        cli_dir, since_ts=since_ts, until_ts=until_ts, include_tmp=include_tmp
    )
    brain_dir = cli_dir / "brain"

    streak_clusters: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    edit_clusters: dict[str, list[dict[str, Any]]] = defaultdict(list)
    trunc_clusters: dict[str, list[tuple[str, str, int]]] = defaultdict(list)
    cache_sinks: list[dict[str, Any]] = []

    scanned_transcripts = 0
    for rec in index:
        cid = rec["conversation_id"]
        tr = brain_dir / cid / ".system_generated" / "logs" / "transcript.jsonl"
        if not tr.is_file():
            continue
        scanned_transcripts += 1
        repo_name = Path(rec["workspace"]).name if rec["workspace"] else "unknown"
        mined = _mine_transcript(tr, cid, repo_name)
        if not mined:
            continue
        for s in mined["streaks"]:
            streak_clusters[(s["family"], s["error_kind"])].append(s)
        if len(mined["edit_misses"]) >= 2:
            top_kind = Counter(m["kind"] for m in mined["edit_misses"]).most_common(1)[0][0]
            edit_clusters[top_kind].append(
                {
                    "cid": mined["cid"],
                    "repo": repo_name,
                    "count": len(mined["edit_misses"]),
                }
            )
        trunc_counts = Counter(mined["trunc_cmds"])
        for fam, cnt in trunc_counts.items():
            if cnt >= 2:
                trunc_clusters[fam].append((mined["cid"], repo_name, cnt))
        if mined["peak_tokens"] >= telemetry.RUNAWAY_CONTEXT_THRESHOLD or (
            mined["kv_drops"] >= 2 and mined["kv_drop_uncached"] >= 50_000
        ):
            cache_sinks.append(
                {
                    "cid": mined["cid"],
                    "repo": repo_name,
                    "peak_tokens": mined["peak_tokens"],
                    "kv_drops": mined["kv_drops"],
                    "kv_drop_uncached": mined["kv_drop_uncached"],
                    "unbounded_reads": mined["unbounded_reads"],
                }
            )

    repo_list = (
        [Path(r).expanduser().resolve() for r in repos]
        if repos is not None
        else telemetry.discover_repos_from_conversations(index)
    )
    fix_clusters = _mine_post_merge_fixes(repo_list, since_ts=since_ts, until_ts=until_ts)

    existing_sigs = _existing_signatures(qfile)
    raw_proposals: list[Proposal] = []

    # 1. Command-fail streak proposals
    for (fam, err_kind), items in streak_clusters.items():
        if len(items) < min_occurrences:
            continue
        repos_set = tuple(sorted({i["repo"] for i in items}))
        max_len = max(i["length"] for i in items)
        skill = _skill_for_cmd_family(fam)
        sig = f"cmd_fail_streak:{fam}:{err_kind}"
        ev = ", ".join(f"{i['repo']}:{i['cid']}({i['length']}x)" for i in items[:4])
        fact = _truncate_fact(
            f"Break `{fam}` retry loops on `{err_kind}` after 2 failures: inspect root cause/env before re-running"
        )
        check = (
            f"After 2 non-zero `{fam}` exits (`{err_kind}`), capture stderr to a log and verify paths/deps/flags "
            f"before a 3rd run"
        )
        rationale = (
            f"Observed {len(items)} command-fail streaks (>=3 consecutive exits, max {max_len}x) "
            f"for `{fam}`/`{err_kind}` across {len(repos_set)} repo(s); stops blind retries."
        )
        raw_proposals.append(
            Proposal(
                signature=sig,
                category="cmd_fail_streak",
                skill=skill,
                kind="pitfall",
                label="measured",
                fact=fact,
                check=check,
                rationale=rationale,
                evidence=ev,
                occurrences=len(items),
                repos=repos_set,
                severity=3,
                already_queued=(skill, sig) in existing_sigs,
            )
        )

    # 2. Repeated edit_file miss proposals
    for kind, items in edit_clusters.items():
        if len(items) < min_occurrences:
            continue
        repos_set = tuple(sorted({i["repo"] for i in items}))
        total_misses = sum(i["count"] for i in items)
        skill = "preferences"
        sig = f"edit_file_miss:{kind}"
        ev = ", ".join(f"{i['repo']}:{i['cid']}({i['count']} misses)" for i in items[:4])
        if kind == "ambiguous_target":
            fact = "Include 2-3 surrounding context lines in `edit_file` Target whenever a symbol or snippet repeats"
            check = "Confirm Target matches exactly once (or read surrounding 5 lines via `read_file`) before `edit_file`"
        else:
            fact = "Re-read the exact target line range with `read_file` immediately before `edit_file` on modified or long-session files"
            check = "Run bounded `read_file(StartLine, EndLine)` right before `edit_file` so Target matches verbatim"
        rationale = (
            f"Observed {total_misses} `edit_file` misses across {len(items)} trajectories "
            f"(dominant cause: `{kind}`); avoids wasted tool turns and broken patches."
        )
        raw_proposals.append(
            Proposal(
                signature=sig,
                category="edit_file_miss",
                skill=skill,
                kind="pitfall",
                label="measured",
                fact=_truncate_fact(fact),
                check=check,
                rationale=rationale,
                evidence=ev,
                occurrences=len(items),
                repos=repos_set,
                severity=2,
                already_queued=(skill, sig) in existing_sigs,
            )
        )

    # 3a. Truncation sink proposals
    for fam, items in trunc_clusters.items():
        if len(items) < min_occurrences:
            continue
        repos_set = tuple(sorted({r for _, r, _ in items}))
        total_trunc = sum(cnt for _, _, cnt in items)
        skill = "milestone"
        sig = f"truncation_sink:{fam}"
        ev = ", ".join(f"{r}:{c}({cnt}x)" for c, r, cnt in items[:4])
        fact = _truncate_fact(
            f"Redirect verbose `{fam}` output to a temp log and inspect only failing lines/tails to avoid truncation sinks"
        )
        check = f"Run `{fam} ... > /tmp/cmd.log 2>&1 || tail -n 60 /tmp/cmd.log` when output can exceed 100 lines"
        rationale = (
            f"Observed {total_trunc} truncated `{fam}` outputs across {len(items)} runs; "
            "prevents context bloat and lost error lines."
        )
        raw_proposals.append(
            Proposal(
                signature=sig,
                category="truncation_sink",
                skill=skill,
                kind="workflow",
                label="measured",
                fact=fact,
                check=check,
                rationale=rationale,
                evidence=ev,
                occurrences=len(items),
                repos=repos_set,
                severity=2,
                already_queued=(skill, sig) in existing_sigs,
            )
        )

    # 3b. KV-cache / context sink proposal
    if len(cache_sinks) >= min_occurrences:
        repos_set = tuple(sorted({s["repo"] for s in cache_sinks}))
        total_uncached = sum(s["kv_drop_uncached"] for s in cache_sinks)
        high_unbounded = sum(1 for s in cache_sinks if s["unbounded_reads"] >= 5)
        cause = "unbounded_reads" if high_unbounded >= max(1, len(cache_sinks) // 2) else "long_context"
        skill = "milestone"
        sig = f"cache_sink:{cause}"
        ev = ", ".join(
            f"{s['repo']}:{s['cid']}(peak={s['peak_tokens']//1000}K,drops={s['kv_drops']})"
            for s in cache_sinks[:4]
        )
        if cause == "unbounded_reads":
            fact = "Bound `read_file` with `StartLine`/`EndLine` and search with `rg -n` first to stay below the 400K context ceiling"
            check = "Use `rg -n` to locate line numbers before `read_file(StartLine, EndLine)` on files >200 lines"
        else:
            fact = "Split broad exploration into a focused `research` subagent so execution workers stay under 400K tokens and avoid KV-cache drops"
            check = "Delegate multi-file codebase surveys to `invoke_subagent(TypeName='research')` before building"
        rationale = (
            f"Observed {len(cache_sinks)} high-context/KV-drop worker runs burning "
            f"{total_uncached // 1000}K uncached tokens on cache drops."
        )
        raw_proposals.append(
            Proposal(
                signature=sig,
                category="cache_sink",
                skill=skill,
                kind="workflow",
                label="measured",
                fact=_truncate_fact(fact),
                check=check,
                rationale=rationale,
                evidence=ev,
                occurrences=len(cache_sinks),
                repos=repos_set,
                severity=3,
                already_queued=(skill, sig) in existing_sigs,
            )
        )

    # 4. Post-merge `fix:` diff proposals
    for cat, slot in fix_clusters.items():
        occ = len(slot["items"])
        if occ < min_occurrences:
            continue
        repos_set = tuple(sorted(slot["repos"]))
        skill = slot["skill"]
        sig = f"post_merge_fix:{cat}"
        ev = "; ".join(slot["items"][:4])
        rationale = (
            f"Mined {occ} post-merge `fix:` commits in category `{cat}` across {len(repos_set)} repo(s); "
            "targets recurring escaped defects before squash-merge."
        )
        raw_proposals.append(
            Proposal(
                signature=sig,
                category="post_merge_fix",
                skill=skill,
                kind="verification",
                label="measured",
                fact=_truncate_fact(slot["fact"]),
                check=slot["check"],
                rationale=rationale,
                evidence=ev,
                occurrences=occ,
                repos=repos_set,
                severity=3,
                already_queued=(skill, sig) in existing_sigs,
            )
        )

    # Rank deterministically by impact/recurrence before capping so --stage is idempotent across re-runs.
    raw_proposals.sort(
        key=lambda p: (p.severity, len(p.repos), p.occurrences, p.signature),
        reverse=True,
    )
    selected = raw_proposals[:max_proposals]

    return {
        "generated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "cli_dir": str(cli_dir),
        "scanned_transcripts": scanned_transcripts,
        "repos_scanned": [str(r) for r in repo_list],
        "regularization": {
            "min_occurrences": min_occurrences,
            "max_proposals": max_proposals,
            "total_candidates_before_cap": len(raw_proposals),
        },
        "proposals": [p.to_dict() for p in selected],
    }


def stage_proposals(
    proposals: list[dict[str, Any]],
    *,
    qfile: Path | None = None,
) -> dict[str, Any]:
    """Stage regularized draft proposals into `skill_queue.py` (pending only; never edits skills/rules)."""
    dest = skill_queue.queue_path(qfile)
    staged: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for p in proposals:
        if not str(p.get("check") or "").strip():
            skipped.append({"signature": p.get("signature"), "reason": "missing_check"})
            continue
        entry, created = skill_queue.append_entry(
            skill=str(p["skill"]),
            fact=str(p["fact"]),
            check=str(p["check"]),
            kind=str(p["kind"]),
            evidence=str(p.get("evidence") or ""),
            label=str(p.get("label") or "measured"),
            rationale=str(p.get("rationale") or ""),
            source="trace_miner",
            signature=str(p.get("signature") or ""),
            occurrences=int(p.get("occurrences") or 1),
            repo=",".join(p.get("repos") or []) or "local-traces",
            qfile=dest,
        )
        if created:
            staged.append({"id": entry["id"], "signature": p["signature"], "skill": entry["skill"]})
        else:
            skipped.append({"id": entry["id"], "signature": p["signature"], "reason": f"exists:{entry.get('status')}"})
    return {"queue_file": str(dest), "staged": staged, "skipped": skipped}


def format_markdown(result: dict[str, Any], stage_result: dict[str, Any] | None = None) -> str:
    reg = result["regularization"]
    props = result["proposals"]
    lines = [
        "# Offline RRSI Trace-Miner Draft Proposals",
        "",
        f"- Generated: `{result['generated_at']}` (offline, read-only)",
        f"- Scanned: **{result['scanned_transcripts']}** transcripts, **{len(result['repos_scanned'])}** git repo(s)",
        f"- Regularization: `min_occurrences={reg['min_occurrences']}`, `max_proposals={reg['max_proposals']}` "
        f"({len(props)} selected of {reg['total_candidates_before_cap']} candidates)",
        "",
    ]
    if not props:
        lines.append("No recurring failure clusters met `--min-occurrences`.")
    else:
        for i, p in enumerate(props, 1):
            queued_tag = " *(already in queue)*" if p.get("already_queued") else ""
            repos_shown = p["repos"][:4]
            repo_summary = ", ".join(repos_shown) if repos_shown else "local"
            if len(p["repos"]) > 4:
                repo_summary += f" (+{len(p['repos']) - 4} more)"
            lines.extend(
                [
                    f"## {i}. `{p['signature']}` -> `{p['skill']}` [{p['kind']}, {p['label']}]{queued_tag}",
                    f"- **Fact:** {p['fact']}",
                    f"- **Check:** {p['check']}",
                    f"- **SIM Rationale:** {p['rationale']}",
                    f"- **Evidence ({p['occurrences']}x across {repo_summary}):** {p['evidence']}",
                    "",
                ]
            )
    if stage_result is not None:
        lines.extend(
            [
                "## Staging Summary (human-gated in `agy/toolkit`)",
                f"- Queue: `{stage_result['queue_file']}`",
                f"- Staged new pending entries: **{len(stage_result['staged'])}**",
                f"- Skipped (already pending/promoted/dismissed): **{len(stage_result['skipped'])}**",
                "- Review & promote inside `agy/toolkit`: `python3 plugins/milestone-flow/scripts/skill_queue.py list`",
            ]
        )
    else:
        lines.append("*(Dry-run preview only. Pass `--stage` to append pending entries to `skill_queue.py`; promotion stays strictly human-gated inside `agy/toolkit`.)*")
    return "\n".join(lines) + "\n"


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="Offline RRSI trajectory miner: drafts regularized check-backed skill_queue proposals."
    )
    ap.add_argument(
        "--cli-dir",
        default=str(Path.home() / ".gemini" / "antigravity-cli"),
        help="Antigravity CLI data directory (read strictly via temp copies).",
    )
    ap.add_argument("--repos", nargs="*", default=None, help="Explicit git repo paths to scan.")
    ap.add_argument("--since", default=None, help="Include traces/commits on or after ISO date or duration (e.g. 14d).")
    ap.add_argument("--until", default=None, help="Include traces/commits before ISO date.")
    ap.add_argument(
        "--min-occurrences",
        type=int,
        default=DEFAULT_MIN_OCCURRENCES,
        help="Minimum recurring trajectories required before proposing a candidate (default: 2).",
    )
    ap.add_argument(
        "--max-proposals",
        type=int,
        default=DEFAULT_MAX_PROPOSALS,
        help="Maximum ranked proposals emitted per run (default: 5).",
    )
    ap.add_argument("--include-tmp", action="store_true", help="Include throwaway /tmp workspaces.")
    ap.add_argument("--stage", action="store_true", help="Stage draft proposals into skill_queue.py as pending.")
    ap.add_argument("--queue", default=None, help="Override skill_queue.py JSONL file.")
    ap.add_argument("--json", dest="as_json", action="store_true", help="Emit JSON output.")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    qfile = skill_queue.queue_path(args.queue)
    try:
        result = mine_proposals(
            Path(args.cli_dir).expanduser(),
            repos=[Path(r) for r in args.repos] if args.repos is not None else None,
            since=args.since,
            until=args.until,
            min_occurrences=args.min_occurrences,
            max_proposals=args.max_proposals,
            include_tmp=args.include_tmp,
            qfile=qfile,
        )
        stage_res = stage_proposals(result["proposals"], qfile=qfile) if args.stage else None
    except (ValueError, OSError) as err:
        print(f"trace_miner: {err}", file=sys.stderr)
        return 1

    if args.as_json:
        payload = {**result, **({"staging": stage_res} if stage_res is not None else {})}
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        sys.stdout.write(format_markdown(result, stage_res))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
