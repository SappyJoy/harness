#!/usr/bin/env python3
"""Read-only local telemetry CLI for milestone-flow & agy 1.5.22 sessions.

Safely reads temp/read-only copies of `~/.gemini/antigravity-cli/conversation_summaries.db`,
`conversations/*.db`, `brain/*/.system_generated/logs/transcript.jsonl`, and local git repo
histories (using `--no-optional-locks`; never mutates `~/.gemini/` or any repository).

Reports:
- post-merge `fix:` rate across local repos
- `milestone-reviewer` & `milestone-evaluator` catch / tightening rates
- KV-cache drop count & uncached token %
- runaway worker runs (`>150` steps or `>=400K` peak prompt tokens)
- non-zero `run_command` rate, `>=3` fail streaks, `sleep` polls, `edit_file` misses,
  truncated outputs, and read-only `conversations/*.db` error steps
- `--since`, `--until`, and `--split-at` / `--compare-m27` cohort comparisons
  in Markdown or JSON.

Python standard library only.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import datetime as dt
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable, TypeVar
from urllib.parse import quote, unquote, urlparse

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import command_guard  # noqa: E402
import hook_utils  # noqa: E402

T = TypeVar("T")

M27_MERGE_ISO = "2026-12-06T00:02:07Z"  # commit 3cf8dd6 (2026-12-06T03:02:07+03:00)
RUNAWAY_STEPS_THRESHOLD = 150
RUNAWAY_CONTEXT_THRESHOLD = 400_000
KV_DROP_MIN_PREV_TOKENS = 10_000
KV_DROP_MIN_UNCACHED = 10_000
COMMAND_FAIL_STREAK_MIN = 3

FIX_SUBJECT_RE = re.compile(r"^(?:fix|revert)(?:\([^)]*\))?!?:\s", re.IGNORECASE)
DOCS_SUBJECT_RE = re.compile(r"^docs(?:\([^)]*\))?!?:\s", re.IGNORECASE)
EXIT_CODE_RE = re.compile(r"Command exited with code\s+(-?\d+)")
NO_BUGS_RE = re.compile(r"^\s*(?:\*{0,2}|#+\s*)no bugs found\b", re.IGNORECASE)
BUG_HINT_RE = re.compile(
    r"\b(?:bug|bugs|defect|defects|regression|regressions|finding|findings|"
    r"high-severity|critical|medium-severity|broken|fails?\b|missing check|issue|issues)\b",
    re.IGNORECASE,
)
EDIT_MISS_RE = re.compile(
    r"target content not found|did not match|failed to match|no match found|multiple occurrences",
    re.IGNORECASE,
)
TRUNCATED_OUTPUT_RE = re.compile(
    r"output was truncated|output truncated|truncated due to being too long|"
    r"<truncated\s+\d+\s+of\s+\d+\s+bytes|truncated to|bytes omitted|lines omitted|\[\.\.\.\s*truncated",
    re.IGNORECASE,
)
CLEAN_VERDICT_RE = re.compile(
    r"(?:^|\n)\s*(?:#+\s*)?(?:\*{0,2}(?:verdict|result|summary)\*{0,2}\s*:?\s*\*{0,2}\s*)?"
    r"(?:\*{0,2})?(?:no bugs found|no defects found|no issues found|0 bugs found)"
    r"(?:\*{0,2})?\s*(?:[.!;—(]|$|\n)",
    re.IGNORECASE,
)
NONE_CLAIM_RE = re.compile(r"^(?:(?:none|n/a)(?:\b|$|\s|\()|[-—]\s*$)", re.IGNORECASE)
DEFECT_LIST_RE = re.compile(
    r"\bfound\s+\*{0,2}[1-9]\d*\s+(?:real\s+)?(?:high|medium|low|critical|concrete)?\s*"
    r"(?:bug|bugs|defect|defects|regression|regressions|finding|findings|issue|issues)\b"
    r"|(?:^|\n)\s*#+\s*(?:findings|high-severity defects|defects|bugs|regressions)\b",
    re.IGNORECASE,
)
REL_DUR_RE = re.compile(r"^(\d+(?:\.\d+)?)([smhdw])$", re.IGNORECASE)
REL_UNIT_SECS = {"s": 1.0, "m": 60.0, "h": 3600.0, "d": 86400.0, "w": 7 * 86400.0}
WORKER_AGENT_NAMES = frozenset({"self", "milestone-runner"})


def read_sqlite_ro(
    db_path: Path,
    query_fn: Callable[[sqlite3.Connection], T],
    *,
    tmp_dir: Path | None = None,
    force_copy: bool = False,
) -> T:
    """Read a SQLite DB strictly read-only (`mode=ro&immutable=1` when static, temp copy + `mode=ro` when WAL exists)."""
    has_wal = Path(f"{db_path}-wal").is_file() or Path(f"{db_path}-shm").is_file()
    if not force_copy and not has_wal:
        uri = f"file:{quote(str(db_path.resolve()), safe='/:')}?mode=ro&immutable=1"
        conn = sqlite3.connect(uri, uri=True)
        try:
            return query_fn(conn)
        finally:
            conn.close()

    own_tmp = tmp_dir is None
    work_dir = Path(tempfile.mkdtemp(prefix="mf-telemetry-ro-")) if own_tmp else tmp_dir
    assert work_dir is not None
    copied: list[Path] = []
    try:
        dst = work_dir / f"{os.getpid()}_{db_path.name}"
        shutil.copy2(db_path, dst)
        copied.append(dst)
        for ext in ("-wal", "-shm"):
            side = Path(f"{db_path}{ext}")
            if side.is_file():
                side_dst = Path(f"{dst}{ext}")
                shutil.copy2(side, side_dst)
                copied.append(side_dst)
        uri = f"file:{quote(str(dst.resolve()), safe='/:')}?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
        try:
            return query_fn(conn)
        finally:
            conn.close()
    finally:
        if own_tmp:
            shutil.rmtree(work_dir, ignore_errors=True)
        else:
            for p in copied:
                p.unlink(missing_ok=True)


def parse_timestamp(raw: str | None, *, now: float | None = None) -> float | None:
    """Parse ISO-8601 date/datetime, SQLite datetime, or relative duration (`14d`, `24h`) to UTC epoch."""
    if not raw:
        return None
    text = str(raw).strip()
    if not text:
        return None
    m = REL_DUR_RE.match(text)
    if m:
        ref = time.time() if now is None else now
        return ref - float(m.group(1)) * REL_UNIT_SECS[m.group(2).lower()]
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    # Trim nanoseconds (>6 fractional digits) for Python fromisoformat compatibility.
    text = re.sub(r"(\.\d{6})\d+", r"\1", text)
    try:
        parsed = dt.datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.timestamp()


def _uri_to_path(uri: str) -> str:
    s = str(uri or "").strip()
    if not s:
        return ""
    if s.startswith("file://"):
        parsed = urlparse(s)
        return unquote(parsed.path)
    return s


def _extract_workspace(workspace_uris: str) -> str:
    if not workspace_uris:
        return ""
    try:
        arr = json.loads(workspace_uris)
        if isinstance(arr, list) and arr:
            return _uri_to_path(str(arr[0]))
    except json.JSONDecodeError:
        pass
    return _uri_to_path(workspace_uris)


def _is_tmp_workspace(ws: str) -> bool:
    if not ws:
        return False
    norm = ws.replace("\\", "/")
    return norm.startswith(("/tmp/", "/var/tmp/", "/private/tmp/")) or "/tmp/" in norm and norm.startswith("/tmp")


def _discover_subagent_descriptors(brain_dir: Path) -> dict[str, dict[str, str]]:
    meta: dict[str, dict[str, str]] = {}
    if not brain_dir.is_dir():
        return meta
    for sub_json in brain_dir.glob("*/.system_generated/subagents/*.json"):
        try:
            data = json.loads(sub_json.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        desc = data.get("subagentDescriptor") if isinstance(data, dict) else None
        if not isinstance(desc, dict):
            continue
        meta[sub_json.stem] = {
            "parent": sub_json.parents[2].name,
            "typeName": str(desc.get("typeName") or "").strip(),
            "role": str(desc.get("role") or "").strip(),
        }
    return meta


def load_conversation_index(
    cli_dir: Path,
    *,
    since_ts: float | None = None,
    until_ts: float | None = None,
    include_tmp: bool = False,
) -> list[dict[str, Any]]:
    """Load conversation metadata strictly read-only from `conversation_summaries.db` + `brain/`."""
    summary_db = cli_dir / "conversation_summaries.db"
    brain_dir = cli_dir / "brain"
    sub_meta = _discover_subagent_descriptors(brain_dir)

    rows_by_cid: dict[str, dict[str, Any]] = {}
    if summary_db.is_file():
        def _query(conn: sqlite3.Connection) -> list[tuple[Any, ...]]:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(conversation_summaries)")}
            wanted = [
                "conversation_id",
                "title" if "title" in cols else "''",
                "step_count" if "step_count" in cols else "0",
                "last_modified_time" if "last_modified_time" in cols else "''",
                "workspace_uris" if "workspace_uris" in cols else "''",
                "agent_name" if "agent_name" in cols else "''",
                "parent_conversation_id" if "parent_conversation_id" in cols else "''",
                "nesting_depth" if "nesting_depth" in cols else "0",
                "killed" if "killed" in cols else "0",
            ]
            return conn.execute(f"SELECT {', '.join(wanted)} FROM conversation_summaries").fetchall()

        try:
            raw_rows = read_sqlite_ro(summary_db, _query)
        except (OSError, sqlite3.Error):
            raw_rows = []
        for cid, title, step_count, lmt, ws_raw, agent_name, parent_id, depth, killed in raw_rows:
            cid_s = str(cid)
            ts = parse_timestamp(str(lmt or ""))
            rows_by_cid[cid_s] = {
                "conversation_id": cid_s,
                "title": str(title or ""),
                "summary_step_count": int(step_count or 0),
                "ts": ts,
                "iso": dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if ts else "",
                "workspace": _extract_workspace(str(ws_raw or "")),
                "agent_name": str(agent_name or "").strip(),
                "parent_id": str(parent_id or "").strip(),
                "nesting_depth": int(depth or 0),
                "killed": bool(killed),
            }

    # Supplement with any transcripts in brain/ missing from summary DB.
    if brain_dir.is_dir():
        for tr in brain_dir.glob("*/.system_generated/logs/transcript.jsonl"):
            cid_s = tr.parents[2].name
            if cid_s in rows_by_cid:
                continue
            try:
                mtime = tr.stat().st_mtime
            except OSError:
                continue
            rows_by_cid[cid_s] = {
                "conversation_id": cid_s,
                "title": "",
                "summary_step_count": 0,
                "ts": mtime,
                "iso": dt.datetime.fromtimestamp(mtime, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "workspace": "",
                "agent_name": "",
                "parent_id": "",
                "nesting_depth": 0,
                "killed": False,
            }

    # Merge subagent descriptors and inherit parent workspace when child lacks one.
    for cid_s, rec in rows_by_cid.items():
        sm = sub_meta.get(cid_s)
        if sm:
            if not rec["agent_name"] and sm["typeName"]:
                rec["agent_name"] = sm["typeName"]
            if not rec["parent_id"] and sm["parent"]:
                rec["parent_id"] = sm["parent"]
                if rec["nesting_depth"] == 0:
                    rec["nesting_depth"] = 1
    for rec in rows_by_cid.values():
        cur_parent = rec["parent_id"]
        hops = 0
        while not rec["workspace"] and cur_parent and hops < 4:
            parent_rec = rows_by_cid.get(cur_parent)
            if not parent_rec:
                break
            if parent_rec["workspace"]:
                rec["workspace"] = parent_rec["workspace"]
                break
            cur_parent = parent_rec["parent_id"]
            hops += 1

    # Filter by workspace & timestamp range.
    out: list[dict[str, Any]] = []
    for rec in rows_by_cid.values():
        if not include_tmp and _is_tmp_workspace(rec["workspace"]):
            continue
        ts = rec["ts"]
        if since_ts is not None and (ts is None or ts < since_ts):
            continue
        if until_ts is not None and (ts is None or ts >= until_ts):
            continue
        out.append(rec)
    out.sort(key=lambda r: (r["ts"] or 0.0, r["conversation_id"]))
    return out


def _extract_full_report(log_dir: Path) -> tuple[str, str]:
    """Read untruncated `(first_prompt, last_send_message)` from `transcript_full.jsonl` if present."""
    full_path = log_dir / "transcript_full.jsonl"
    if not full_path.is_file():
        return "", ""
    first_prompt = ""
    last_send = ""
    try:
        with full_path.open("r", encoding="utf-8", errors="replace") as fh:
            for raw in fh:
                if not raw.strip():
                    continue
                if not first_prompt and ('"USER_INPUT"' in raw or '"SYSTEM_MESSAGE"' in raw):
                    try:
                        obj = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    c = str(obj.get("content") or "")
                    if c:
                        first_prompt = c[:500]
                if '"send_message"' not in raw:
                    continue
                try:
                    obj = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                for tc in obj.get("tool_calls") or []:
                    if isinstance(tc, dict) and tc.get("name") == "send_message":
                        args = tc.get("args") or {}
                        msg = hook_utils.decode_tool_arg(args.get("Message") or args.get("message"))
                        if isinstance(msg, str) and msg.strip():
                            last_send = msg
    except OSError:
        return "", ""
    return first_prompt, last_send


def classify_reviewer_message(message: str) -> str:
    """Classify a `milestone-reviewer` report as 'caught', 'clean', or 'unknown'."""
    text = (message or "").strip().lstrip('"')
    if not text:
        return "unknown"
    first_lines = "\n".join(text.splitlines()[:4])
    has_clean_verdict = bool(
        NO_BUGS_RE.match(text)
        or re.search(
            r"\b(?:no bugs found|no defects found|no issues found|0 bugs found)(?:\*{0,2})?\s*(?:[.!;—(]|$|\n)",
            first_lines,
            re.I,
        )
        or CLEAN_VERDICT_RE.search(text)
    )
    if has_clean_verdict and not DEFECT_LIST_RE.search(text):
        return "clean"
    scrubbed = re.sub(r"\b(?:no|0)\s+(?:bugs|defects|issues)\s+found\b", "", text, flags=re.I)
    if BUG_HINT_RE.search(scrubbed):
        return "caught"
    return "unknown"


def _split_markdown_table_line(line: str) -> list[str]:
    """Split a Markdown table row on unescaped `|` outside backtick spans."""
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    cells: list[str] = []
    buf: list[str] = []
    in_code = False
    i = 0
    n = len(s)
    while i < n:
        ch = s[i]
        if ch == "\\" and i + 1 < n and s[i + 1] == "|":
            buf.append("|")
            i += 2
            continue
        if ch == "`":
            in_code = not in_code
            buf.append(ch)
            i += 1
            continue
        if ch == "|" and not in_code:
            cells.append("".join(buf).strip())
            buf.clear()
            i += 1
            continue
        buf.append(ch)
        i += 1
    cells.append("".join(buf).strip())
    return cells


def _parse_markdown_table_rows(text: str) -> list[list[str]]:
    rows: list[list[str]] = []
    for line in text.splitlines():
        s = line.strip()
        if not (s.startswith("|") and s.endswith("|")):
            continue
        cells = _split_markdown_table_line(s)
        if not cells or all(re.fullmatch(r":?-+:?", c or "-") for c in cells):
            continue
        rows.append(cells)
    return rows


def classify_evaluator_message(message: str, *, initial_prompt: str = "") -> tuple[str, bool]:
    """Return `(mode, caught_or_tightened)` for a `milestone-evaluator` report.

    `mode` is `'plan'`, `'gate'`, or `'unknown'`.
    """
    text = (message or "").strip()
    if not text:
        return "unknown", False
    rows = _parse_markdown_table_rows(text)
    if not rows:
        return "unknown", False

    header = [c.lower() for c in rows[0]]
    body = rows[1:] if len(rows) > 1 else []
    if not body:
        return "unknown", False

    if "needs" in header or ("plan checks" in initial_prompt.lower() and "verdict" not in header):
        needs_idx = header.index("needs") if "needs" in header else (len(header) - 1)
        tightened = False
        for row in body:
            if needs_idx < len(row):
                val = re.sub(r"[`*_]", "", row[needs_idx]).strip().lower()
                if val and val not in ("nothing", "none", "-", "n/a"):
                    tightened = True
                    break
        return "plan", tightened

    if "verdict" in header:
        v_idx = header.index("verdict")
        caught = False
        for row in body:
            if v_idx < len(row):
                val = re.sub(r"[`*_]", "", row[v_idx]).strip().lower()
                if val.startswith("fail") or "not checked" in val:
                    caught = True
                    break
        m = re.search(r"Log claims the diff does not support:[ \t]*([^\n]*)", text, re.IGNORECASE)
        if m:
            claim = re.sub(r"^[`*_.\s]+", "", m.group(1)).strip()
            if not claim:
                rest = text[m.end() :]
                for nxt in rest.splitlines():
                    cand = nxt.strip()
                    if cand:
                        claim = cand
                        break
            if claim and not NONE_CLAIM_RE.match(claim):
                caught = True
        return "gate", caught

    return "unknown", False


def _extract_command_exit_code(content: str, status: str) -> int | None:
    m = EXIT_CODE_RE.search(content)
    if m:
        try:
            return int(m.group(1))
        except ValueError:
            pass
    if status == "ERROR":
        return 1
    return None


def analyze_transcript(transcript_path: Path) -> dict[str, Any]:
    """Extract token, KV-cache drop, command streak, edit-miss, and report metrics from transcript.jsonl."""
    total_input = 0
    total_cache_read = 0
    total_output = 0
    peak_tokens = 0
    planner_steps = 0
    max_step_index = 0
    kv_drops = 0
    kv_drop_uncached = 0
    auto_compactions = 0
    manual_compactions = 0

    run_cmd_total = 0
    run_cmd_nonzero = 0
    cur_cmd_streak = 0
    cmd_fail_streaks = 0
    max_cmd_streak = 0
    sleep_polls = 0
    edit_misses = 0
    truncated_outputs = 0

    pending_tools: list[tuple[str, dict[str, Any]]] = []
    recent_types: list[tuple[str, str]] = []
    prev_total = 0
    prev_cache_read = 0
    saw_checkpoint_since_planner = False
    first_prompt = ""
    last_send_message = ""
    last_planner_text = ""

    def flush_streak() -> None:
        nonlocal cur_cmd_streak, cmd_fail_streaks, max_cmd_streak
        if cur_cmd_streak >= COMMAND_FAIL_STREAK_MIN:
            cmd_fail_streaks += 1
        if cur_cmd_streak > max_cmd_streak:
            max_cmd_streak = cur_cmd_streak
        cur_cmd_streak = 0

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
            if isinstance(si, int) and si > max_step_index:
                max_step_index = si

            etype = str(obj.get("type") or "")
            content = str(obj.get("content") or "")
            status = str(obj.get("status") or "")
            err = str(obj.get("error") or "")

            if not first_prompt and etype in ("USER_INPUT", "SYSTEM_MESSAGE") and content:
                first_prompt = content[:400]

            if etype == "CHECKPOINT":
                manual = any(t == "USER_INPUT" and "/compact" in c.lower() for t, c in recent_types[-4:])
                if manual:
                    manual_compactions += 1
                else:
                    auto_compactions += 1
                saw_checkpoint_since_planner = True

            elif etype == "PLANNER_RESPONSE":
                inp = int(obj.get("input_tokens") or 0)
                cr = int(obj.get("cache_read_tokens") or 0)
                out_tok = int(obj.get("output_tokens") or 0)
                tot = inp + cr
                if tot > 0:
                    if planner_steps > 0 and prev_total >= KV_DROP_MIN_PREV_TOKENS:
                        dropped = (
                            saw_checkpoint_since_planner
                            or (cr == 0 and inp >= KV_DROP_MIN_UNCACHED)
                            or (prev_cache_read > 0 and cr < 0.5 * prev_cache_read and inp >= KV_DROP_MIN_UNCACHED)
                        )
                        if dropped:
                            kv_drops += 1
                            kv_drop_uncached += inp
                    planner_steps += 1
                    total_input += inp
                    total_cache_read += cr
                    total_output += out_tok
                    if tot > peak_tokens:
                        peak_tokens = tot
                    prev_total = tot
                    prev_cache_read = cr
                    saw_checkpoint_since_planner = False

                if content.strip():
                    last_planner_text = content

                tcs = obj.get("tool_calls") or []
                pending_tools = []
                if isinstance(tcs, list):
                    for tc in tcs:
                        if not isinstance(tc, dict):
                            continue
                        tname = str(tc.get("name") or "")
                        targs = tc.get("args") if isinstance(tc.get("args"), dict) else {}
                        pending_tools.append((tname, targs))
                        if tname == "send_message":
                            msg = hook_utils.decode_tool_arg(targs.get("Message") or targs.get("message"))
                            if isinstance(msg, str) and msg.strip():
                                last_send_message = msg
                        elif tname == "run_command":
                            cmd_raw = hook_utils.decode_tool_arg(targs.get("CommandLine") or targs.get("command"))
                            if isinstance(cmd_raw, str) and command_guard.detect_sleep_poll(cmd_raw):
                                sleep_polls += 1

            elif etype == "GENERIC":
                tool_name, _ = pending_tools.pop(0) if pending_tools else ("", {})
                if TRUNCATED_OUTPUT_RE.search(content):
                    truncated_outputs += 1

                if tool_name == "run_command":
                    run_cmd_total += 1
                    code = _extract_command_exit_code(content, status)
                    if code is not None and code != 0:
                        run_cmd_nonzero += 1
                        cur_cmd_streak += 1
                    else:
                        flush_streak()
                elif tool_name == "edit_file":
                    combined = f"{err}\n{content}"
                    if status == "ERROR" or EDIT_MISS_RE.search(combined):
                        edit_misses += 1
                else:
                    if not tool_name and "Command exited with code " in content:
                        run_cmd_total += 1
                        code = _extract_command_exit_code(content, status)
                        if code is not None and code != 0:
                            run_cmd_nonzero += 1
                            cur_cmd_streak += 1
                        else:
                            flush_streak()

            recent_types.append((etype, content[:120]))
            if len(recent_types) > 6:
                recent_types.pop(0)

    flush_streak()
    return {
        "planner_steps": planner_steps,
        "max_step_index": max_step_index,
        "peak_tokens": peak_tokens,
        "total_input_tokens": total_input,
        "total_cache_read_tokens": total_cache_read,
        "total_output_tokens": total_output,
        "kv_cache_drops": kv_drops,
        "kv_cache_drop_uncached_tokens": kv_drop_uncached,
        "auto_compactions": auto_compactions,
        "manual_compactions": manual_compactions,
        "run_command_total": run_cmd_total,
        "run_command_nonzero": run_cmd_nonzero,
        "command_fail_streaks": cmd_fail_streaks,
        "max_command_fail_streak": max_cmd_streak,
        "sleep_poll_commands": sleep_polls,
        "edit_file_misses": edit_misses,
        "truncated_tool_outputs": truncated_outputs,
        "first_prompt": first_prompt,
        "final_report": last_send_message or last_planner_text,
    }


def _scan_conv_db(db_path: Path, tmp_dir: Path) -> tuple[int, int]:
    """Return `(step_rows, error_rows)` from a read-only temp copy of `conversations/<cid>.db`."""
    def _query(conn: sqlite3.Connection) -> tuple[int, int]:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "steps" not in tables:
            return 0, 0
        cols = {r[1] for r in conn.execute("PRAGMA table_info(steps)")}
        if "error_details" in cols:
            row = conn.execute(
                "SELECT count(*), COALESCE(sum(CASE WHEN error_details IS NOT NULL AND length(error_details) > 0 THEN 1 ELSE 0 END), 0) FROM steps"
            ).fetchone()
            return int(row[0] or 0), int(row[1] or 0)
        row = conn.execute("SELECT count(*) FROM steps").fetchone()
        return int(row[0] or 0), 0

    try:
        return read_sqlite_ro(db_path, _query, tmp_dir=tmp_dir)
    except (OSError, sqlite3.Error):
        return 0, 0


def analyze_conversations(
    cli_dir: Path,
    *,
    since_ts: float | None = None,
    until_ts: float | None = None,
    include_tmp: bool = False,
    scan_conv_db: bool = True,
) -> list[dict[str, Any]]:
    """Analyze all matched conversations strictly read-only."""
    index = load_conversation_index(cli_dir, since_ts=since_ts, until_ts=until_ts, include_tmp=include_tmp)
    brain_dir = cli_dir / "brain"
    conv_dir = cli_dir / "conversations"
    analyzed: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory(prefix="mf-telemetry-convs-") as tmp_str:
        tmp_dir = Path(tmp_str)
        for rec in index:
            cid = rec["conversation_id"]
            tr = brain_dir / cid / ".system_generated" / "logs" / "transcript.jsonl"
            tstats = analyze_transcript(tr) if tr.is_file() else {}

            conv_db_steps = 0
            conv_db_errors = 0
            conv_db_scanned = False
            if scan_conv_db:
                cdb = conv_dir / f"{cid}.db"
                if cdb.is_file():
                    conv_db_steps, conv_db_errors = _scan_conv_db(cdb, tmp_dir)
                    conv_db_scanned = True

            eff_steps = max(
                int(rec.get("summary_step_count") or 0),
                int(tstats.get("max_step_index") or 0),
                conv_db_steps,
            )
            agent = rec["agent_name"]
            rev_verdict = ""
            eval_mode = ""
            eval_hit = False
            if agent in ("milestone-reviewer", "milestone-evaluator"):
                full_prompt, full_report = _extract_full_report(tr.parent)
                report_text = full_report or tstats.get("final_report", "")
                prompt_text = full_prompt or tstats.get("first_prompt", "")
                if agent == "milestone-reviewer":
                    rev_verdict = classify_reviewer_message(report_text)
                else:
                    eval_mode, eval_hit = classify_evaluator_message(report_text, initial_prompt=prompt_text)

            analyzed.append(
                {
                    **rec,
                    "repo_name": Path(rec["workspace"]).name if rec["workspace"] else "",
                    "effective_steps": eff_steps,
                    "planner_steps": int(tstats.get("planner_steps") or 0),
                    "peak_tokens": int(tstats.get("peak_tokens") or 0),
                    "total_input_tokens": int(tstats.get("total_input_tokens") or 0),
                    "total_cache_read_tokens": int(tstats.get("total_cache_read_tokens") or 0),
                    "total_output_tokens": int(tstats.get("total_output_tokens") or 0),
                    "kv_cache_drops": int(tstats.get("kv_cache_drops") or 0),
                    "kv_cache_drop_uncached_tokens": int(tstats.get("kv_cache_drop_uncached_tokens") or 0),
                    "auto_compactions": int(tstats.get("auto_compactions") or 0),
                    "manual_compactions": int(tstats.get("manual_compactions") or 0),
                    "run_command_total": int(tstats.get("run_command_total") or 0),
                    "run_command_nonzero": int(tstats.get("run_command_nonzero") or 0),
                    "command_fail_streaks": int(tstats.get("command_fail_streaks") or 0),
                    "max_command_fail_streak": int(tstats.get("max_command_fail_streak") or 0),
                    "sleep_poll_commands": int(tstats.get("sleep_poll_commands") or 0),
                    "edit_file_misses": int(tstats.get("edit_file_misses") or 0),
                    "truncated_tool_outputs": int(tstats.get("truncated_tool_outputs") or 0),
                    "conv_db_scanned": conv_db_scanned,
                    "conv_db_error_steps": conv_db_errors,
                    "reviewer_verdict": rev_verdict,
                    "evaluator_mode": eval_mode,
                    "evaluator_hit": eval_hit,
                }
            )
    return analyzed


def discover_repos_from_conversations(convs: list[dict[str, Any]]) -> list[Path]:
    """Return unique existing git repositories observed in conversation workspaces."""
    seen: set[Path] = set()
    repos: list[Path] = []
    for c in convs:
        ws = c.get("workspace") or ""
        if not ws:
            continue
        p = Path(ws)
        if not p.is_dir():
            continue
        r = subprocess.run(
            ["git", "--no-optional-locks", "-C", str(p), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
        )
        if r.returncode != 0:
            continue
        top = Path(r.stdout.strip()).resolve()
        if top not in seen and top.is_dir():
            seen.add(top)
            repos.append(top)
    repos.sort(key=lambda p: p.name)
    return repos


def resolve_default_branch(repo: Path) -> str:
    """Resolve `main` or `master` before falling back to `HEAD` so WIP branches don't pollute post-merge stats."""
    for ref in ("refs/heads/main", "refs/heads/master"):
        r = subprocess.run(
            ["git", "--no-optional-locks", "-C", str(repo), "rev-parse", "--verify", "--quiet", ref],
            capture_output=True,
            text=True,
        )
        if r.returncode == 0:
            return ref.split("/")[-1]
    return "HEAD"


def analyze_git_repos(
    repos: list[Path],
    *,
    since_ts: float | None = None,
    until_ts: float | None = None,
) -> list[dict[str, Any]]:
    """Read first-parent main-line commits strictly read-only (`--no-optional-locks`)."""
    commits: list[dict[str, Any]] = []
    for repo in repos:
        if not repo.is_dir():
            continue
        target_ref = resolve_default_branch(repo)
        cmd = [
            "git",
            "--no-optional-locks",
            "-C",
            str(repo),
            "log",
            "--first-parent",
            "--format=%H\x1f%at\x1f%aI\x1f%s",
            target_ref,
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            continue
        for line in res.stdout.splitlines():
            parts = line.split("\x1f", 3)
            if len(parts) != 4:
                continue
            sha, at_s, iso, subject = parts
            try:
                ts = float(at_s)
            except ValueError:
                continue
            if since_ts is not None and ts < since_ts:
                continue
            if until_ts is not None and ts >= until_ts:
                continue
            is_fix = bool(FIX_SUBJECT_RE.match(subject))
            is_docs = bool(DOCS_SUBJECT_RE.match(subject))
            commits.append(
                {
                    "repo": repo.name,
                    "repo_path": str(repo),
                    "sha": sha[:10],
                    "ts": ts,
                    "iso": iso,
                    "subject": subject,
                    "is_fix": is_fix,
                    "is_docs": is_docs,
                }
            )
    commits.sort(key=lambda c: (c["ts"], c["repo"], c["sha"]))
    return commits


def _pct(num: float, den: float) -> float:
    return round(100.0 * num / den, 1) if den > 0 else 0.0


def summarize_cohort(convs: list[dict[str, Any]], commits: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate conversation and git metrics for one time cohort."""
    workers = [c for c in convs if c["agent_name"] in WORKER_AGENT_NAMES]
    reviewers = [c for c in convs if c["agent_name"] == "milestone-reviewer"]
    evaluators = [c for c in convs if c["agent_name"] == "milestone-evaluator"]
    orchestrators = [c for c in convs if not c["agent_name"] and c["nesting_depth"] == 0]

    # Git post-merge fix rate
    per_repo_counts: dict[str, dict[str, int]] = defaultdict(lambda: {"main_commits": 0, "non_doc": 0, "fix": 0})
    for cm in commits:
        slot = per_repo_counts[cm["repo"]]
        slot["main_commits"] += 1
        if not cm["is_docs"]:
            slot["non_doc"] += 1
        if cm["is_fix"]:
            slot["fix"] += 1
    total_main = len(commits)
    non_doc_main = sum(1 for cm in commits if not cm["is_docs"])
    post_fixes = [cm for cm in commits if cm["is_fix"]]

    # Reviewer & Evaluator
    rev_caught = sum(1 for c in reviewers if c["reviewer_verdict"] == "caught")
    rev_clean = sum(1 for c in reviewers if c["reviewer_verdict"] == "clean")
    rev_unknown = len(reviewers) - rev_caught - rev_clean

    eval_plans = [c for c in evaluators if c["evaluator_mode"] == "plan"]
    eval_gates = [c for c in evaluators if c["evaluator_mode"] == "gate"]
    eval_plan_tight = sum(1 for c in eval_plans if c["evaluator_hit"])
    eval_gate_caught = sum(1 for c in eval_gates if c["evaluator_hit"])

    # KV-cache & compactions
    tot_in = sum(c["total_input_tokens"] for c in convs)
    tot_cr = sum(c["total_cache_read_tokens"] for c in convs)
    tot_prompt = tot_in + tot_cr
    kv_drops = sum(c["kv_cache_drops"] for c in convs)
    kv_drop_uncached = sum(c["kv_cache_drop_uncached_tokens"] for c in convs)
    auto_cp = sum(c["auto_compactions"] for c in convs)
    manual_cp = sum(c["manual_compactions"] for c in convs)

    # Runaway worker runs (>150 steps or >=400K peak prompt tokens)
    runaway_steps = [c for c in workers if c["effective_steps"] > RUNAWAY_STEPS_THRESHOLD]
    runaway_ctx = [c for c in workers if c["peak_tokens"] >= RUNAWAY_CONTEXT_THRESHOLD]
    runaway_either = [
        c for c in workers
        if c["effective_steps"] > RUNAWAY_STEPS_THRESHOLD or c["peak_tokens"] >= RUNAWAY_CONTEXT_THRESHOLD
    ]
    top_runaways = sorted(
        runaway_either,
        key=lambda c: (c["effective_steps"], c["peak_tokens"]),
        reverse=True,
    )[:10]

    # Commands & errors
    cmd_total = sum(c["run_command_total"] for c in convs)
    cmd_nonzero = sum(c["run_command_nonzero"] for c in convs)
    cmd_streaks = sum(c["command_fail_streaks"] for c in convs)
    max_streak = max((c["max_command_fail_streak"] for c in convs), default=0)
    sleep_polls = sum(c["sleep_poll_commands"] for c in convs)
    edit_misses = sum(c["edit_file_misses"] for c in convs)
    trunc_outs = sum(c["truncated_tool_outputs"] for c in convs)
    db_scanned = sum(1 for c in convs if c["conv_db_scanned"])
    db_errors = sum(c["conv_db_error_steps"] for c in convs)

    return {
        "conversations": {
            "total": len(convs),
            "orchestrators": len(orchestrators),
            "workers": len(workers),
            "reviewers": len(reviewers),
            "evaluators": len(evaluators),
        },
        "git": {
            "repos": len(per_repo_counts),
            "main_commits": total_main,
            "non_doc_main_commits": non_doc_main,
            "post_merge_fix_commits": len(post_fixes),
            "post_merge_fix_rate_pct": _pct(len(post_fixes), non_doc_main),
            "per_repo": {
                k: {**v, "fix_rate_pct": _pct(v["fix"], v["non_doc"])}
                for k, v in sorted(per_repo_counts.items())
            },
            "recent_fixes": [
                {"repo": cm["repo"], "sha": cm["sha"], "iso": cm["iso"][:10], "subject": cm["subject"]}
                for cm in reversed(post_fixes[-15:])
            ],
        },
        "reviewer": {
            "total": len(reviewers),
            "caught": rev_caught,
            "clean": rev_clean,
            "unknown": rev_unknown,
            "catch_rate_pct": _pct(rev_caught, rev_caught + rev_clean),
        },
        "evaluator": {
            "total": len(evaluators),
            "plan_total": len(eval_plans),
            "plan_tightened": eval_plan_tight,
            "plan_tighten_rate_pct": _pct(eval_plan_tight, len(eval_plans)),
            "gate_total": len(eval_gates),
            "gate_caught": eval_gate_caught,
            "gate_catch_rate_pct": _pct(eval_gate_caught, len(eval_gates)),
        },
        "kv_cache": {
            "total_prompt_tokens": tot_prompt,
            "total_uncached_tokens": tot_in,
            "total_cache_read_tokens": tot_cr,
            "cache_hit_rate_pct": _pct(tot_cr, tot_prompt),
            "kv_cache_drops": kv_drops,
            "kv_cache_drop_uncached_tokens": kv_drop_uncached,
            "kv_cache_drop_uncached_pct": _pct(kv_drop_uncached, tot_in),
            "auto_compactions": auto_cp,
            "manual_compactions": manual_cp,
        },
        "runaway": {
            "worker_runs": len(workers),
            "steps_gt_150": len(runaway_steps),
            "context_ge_400k": len(runaway_ctx),
            "either": len(runaway_either),
            "either_rate_pct": _pct(len(runaway_either), len(workers)),
            "max_steps": max((c["effective_steps"] for c in workers), default=0),
            "max_peak_tokens": max((c["peak_tokens"] for c in workers), default=0),
            "top_offenders": [
                {
                    "cid": c["conversation_id"][:8],
                    "agent": c["agent_name"],
                    "repo": c["repo_name"],
                    "steps": c["effective_steps"],
                    "peak_tokens": c["peak_tokens"],
                    "date": c["iso"][:10],
                }
                for c in top_runaways
            ],
        },
        "commands": {
            "run_command_total": cmd_total,
            "run_command_nonzero": cmd_nonzero,
            "run_command_nonzero_pct": _pct(cmd_nonzero, cmd_total),
            "command_fail_streaks_ge3": cmd_streaks,
            "max_command_fail_streak": max_streak,
            "sleep_poll_commands": sleep_polls,
            "edit_file_misses": edit_misses,
            "truncated_tool_outputs": trunc_outs,
            "conv_db_scanned": db_scanned,
            "conv_db_error_steps": db_errors,
        },
    }


def build_report(
    cli_dir: Path,
    *,
    repos: list[Path] | None = None,
    since: str | None = None,
    until: str | None = None,
    split_at: str | None = None,
    include_tmp: bool = False,
    scan_conv_db: bool = True,
) -> dict[str, Any]:
    """Run full read-only telemetry aggregation and optional before/after cohort split."""
    since_ts = parse_timestamp(since) if since else None
    until_ts = parse_timestamp(until) if until else None
    split_ts = parse_timestamp(split_at) if split_at else None

    if since and since_ts is None:
        raise ValueError(f"invalid --since timestamp: {since!r}")
    if until and until_ts is None:
        raise ValueError(f"invalid --until timestamp: {until!r}")
    if split_at and split_ts is None:
        raise ValueError(f"invalid --split-at timestamp: {split_at!r}")

    convs = analyze_conversations(
        cli_dir,
        since_ts=since_ts,
        until_ts=until_ts,
        include_tmp=include_tmp,
        scan_conv_db=scan_conv_db,
    )
    repo_list = [Path(r).expanduser().resolve() for r in repos] if repos else discover_repos_from_conversations(convs)
    commits = analyze_git_repos(repo_list, since_ts=since_ts, until_ts=until_ts)

    report: dict[str, Any] = {
        "generated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "cli_dir": str(cli_dir),
        "repos": [str(r) for r in repo_list],
        "filters": {"since": since, "until": until, "split_at": split_at, "include_tmp": include_tmp},
        "overall": summarize_cohort(convs, commits),
    }

    if split_ts is not None:
        before_convs = [c for c in convs if (c["ts"] or 0.0) < split_ts]
        after_convs = [c for c in convs if (c["ts"] or 0.0) >= split_ts]
        before_commits = [cm for cm in commits if cm["ts"] < split_ts]
        after_commits = [cm for cm in commits if cm["ts"] >= split_ts]
        before = summarize_cohort(before_convs, before_commits)
        after = summarize_cohort(after_convs, after_commits)
        report["comparison"] = {
            "split_at": split_at,
            "before": before,
            "after": after,
            "deltas": {
                "post_merge_fix_rate_pp": round(
                    after["git"]["post_merge_fix_rate_pct"] - before["git"]["post_merge_fix_rate_pct"], 1
                ),
                "reviewer_catch_rate_pp": round(
                    after["reviewer"]["catch_rate_pct"] - before["reviewer"]["catch_rate_pct"], 1
                ),
                "evaluator_gate_catch_rate_pp": round(
                    after["evaluator"]["gate_catch_rate_pct"] - before["evaluator"]["gate_catch_rate_pct"], 1
                ),
                "kv_cache_drop_uncached_pp": round(
                    after["kv_cache"]["kv_cache_drop_uncached_pct"] - before["kv_cache"]["kv_cache_drop_uncached_pct"], 1
                ),
                "runaway_worker_rate_pp": round(
                    after["runaway"]["either_rate_pct"] - before["runaway"]["either_rate_pct"], 1
                ),
                "run_command_nonzero_pp": round(
                    after["commands"]["run_command_nonzero_pct"] - before["commands"]["run_command_nonzero_pct"], 1
                ),
            },
        }
    return report


def _fmt_tok(n: int) -> str:
    if n >= 1_000_000_000:
        return f"{n / 1_000_000_000:.2f}B"
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}K"
    return str(n)


def format_markdown(report: dict[str, Any]) -> str:
    ov = report["overall"]
    git = ov["git"]
    rev = ov["reviewer"]
    ev = ov["evaluator"]
    kv = ov["kv_cache"]
    run = ov["runaway"]
    cmd = ov["commands"]

    lines = [
        "# Milestone-Flow Local Telemetry",
        "",
        f"- Generated: `{report['generated_at']}` (read-only)",
        f"- Conversations: **{ov['conversations']['total']}** "
        f"(orchestrators: {ov['conversations']['orchestrators']}, workers: {ov['conversations']['workers']}, "
        f"reviewers: {ov['conversations']['reviewers']}, evaluators: {ov['conversations']['evaluators']})",
        f"- Repositories scanned: **{git['repos']}** ({git['main_commits']} first-parent commits)",
    ]
    flt = report["filters"]
    if flt.get("since") or flt.get("until"):
        lines.append(f"- Window: `since={flt.get('since') or 'all'}` `until={flt.get('until') or 'now'}`")

    lines.extend(
        [
            "",
            "## Summary",
            "",
            "| Metric | Value | Detail |",
            "|---|---|---|",
            f"| Post-merge `fix:` rate | **{git['post_merge_fix_rate_pct']}%** | {git['post_merge_fix_commits']} / {git['non_doc_main_commits']} non-doc main commits |",
            f"| `milestone-reviewer` catch rate | **{rev['catch_rate_pct']}%** | {rev['caught']} caught / {rev['caught'] + rev['clean']} classified ({rev['unknown']} unknown) |",
            f"| `milestone-evaluator` gate catch rate | **{ev['gate_catch_rate_pct']}%** | {ev['gate_caught']} / {ev['gate_total']} gate runs; plan tightening {ev['plan_tighten_rate_pct']}% ({ev['plan_tightened']}/{ev['plan_total']}) |",
            f"| KV-cache drop uncached % | **{kv['kv_cache_drop_uncached_pct']}%** | {kv['kv_cache_drops']} drops burned {_fmt_tok(kv['kv_cache_drop_uncached_tokens'])} / {_fmt_tok(kv['total_uncached_tokens'])} uncached (overall cache hit {kv['cache_hit_rate_pct']}%) |",
            f"| Auto / manual compactions | **{kv['auto_compactions']} / {kv['manual_compactions']}** | total prompt {_fmt_tok(kv['total_prompt_tokens'])} |",
            f"| Runaway worker runs | **{run['either']} ({run['either_rate_pct']}%)** | >150 steps: {run['steps_gt_150']}, >=400K ctx: {run['context_ge_400k']} (max {run['max_steps']} steps / {_fmt_tok(run['max_peak_tokens'])}) |",
            f"| Non-zero `run_command` & streaks | **{cmd['run_command_nonzero_pct']}%** | {cmd['run_command_nonzero']} / {cmd['run_command_total']} cmds; **{cmd['command_fail_streaks_ge3']}** fail streaks (>=3, max {cmd['max_command_fail_streak']}) |",
            f"| `sleep` polls / `edit_file` misses / truncated | **{cmd['sleep_poll_commands']} / {cmd['edit_file_misses']} / {cmd['truncated_tool_outputs']}** | conv DB error steps: {cmd['conv_db_error_steps']} ({cmd['conv_db_scanned']} DBs) |",
        ]
    )

    if "comparison" in report:
        cmp = report["comparison"]
        b, a, d = cmp["before"], cmp["after"], cmp["deltas"]
        lines.extend(
            [
                "",
                f"## Cohort Comparison (`split_at={cmp['split_at']}`)",
                "",
                "| Metric | Before | After | Delta |",
                "|---|---|---|---|",
                f"| Conversations (workers) | {b['conversations']['total']} ({b['conversations']['workers']}) | {a['conversations']['total']} ({a['conversations']['workers']}) | — |",
                f"| Post-merge `fix:` rate | {b['git']['post_merge_fix_rate_pct']}% ({b['git']['post_merge_fix_commits']}/{b['git']['non_doc_main_commits']}) | {a['git']['post_merge_fix_rate_pct']}% ({a['git']['post_merge_fix_commits']}/{a['git']['non_doc_main_commits']}) | {d['post_merge_fix_rate_pp']:+.1f} pp |",
                f"| Reviewer catch rate | {b['reviewer']['catch_rate_pct']}% ({b['reviewer']['caught']}/{b['reviewer']['caught'] + b['reviewer']['clean']}) | {a['reviewer']['catch_rate_pct']}% ({a['reviewer']['caught']}/{a['reviewer']['caught'] + a['reviewer']['clean']}) | {d['reviewer_catch_rate_pp']:+.1f} pp |",
                f"| Evaluator gate catch rate | {b['evaluator']['gate_catch_rate_pct']}% ({b['evaluator']['gate_caught']}/{b['evaluator']['gate_total']}) | {a['evaluator']['gate_catch_rate_pct']}% ({a['evaluator']['gate_caught']}/{a['evaluator']['gate_total']}) | {d['evaluator_gate_catch_rate_pp']:+.1f} pp |",
                f"| KV-cache drop uncached % | {b['kv_cache']['kv_cache_drop_uncached_pct']}% ({b['kv_cache']['kv_cache_drops']} drops) | {a['kv_cache']['kv_cache_drop_uncached_pct']}% ({a['kv_cache']['kv_cache_drops']} drops) | {d['kv_cache_drop_uncached_pp']:+.1f} pp |",
                f"| Runaway worker runs | {b['runaway']['either']} ({b['runaway']['either_rate_pct']}%) | {a['runaway']['either']} ({a['runaway']['either_rate_pct']}%) | {d['runaway_worker_rate_pp']:+.1f} pp |",
                f"| Non-zero `run_command` % | {b['commands']['run_command_nonzero_pct']}% ({b['commands']['command_fail_streaks_ge3']} streaks) | {a['commands']['run_command_nonzero_pct']}% ({a['commands']['command_fail_streaks_ge3']} streaks) | {d['run_command_nonzero_pp']:+.1f} pp |",
                f"| `sleep` polls / `edit_file` misses | {b['commands']['sleep_poll_commands']} / {b['commands']['edit_file_misses']} | {a['commands']['sleep_poll_commands']} / {a['commands']['edit_file_misses']} | — |",
            ]
        )

    if git["per_repo"]:
        lines.extend(
            [
                "",
                "## Per-Repo Post-Merge `fix:` Rate",
                "",
                "| Repo | Main commits | Non-doc | Post-merge `fix:` | Rate |",
                "|---|---|---|---|---|",
            ]
        )
        for repo_name, stats in git["per_repo"].items():
            lines.append(
                f"| {repo_name} | {stats['main_commits']} | {stats['non_doc']} | {stats['fix']} | {stats['fix_rate_pct']}% |"
            )

    if run["top_offenders"]:
        lines.extend(
            [
                "",
                "## Top Runaway Worker Runs (>150 steps or >=400K ctx)",
                "",
                "| Date | CID | Agent | Repo | Steps | Peak tokens |",
                "|---|---|---|---|---|---|",
            ]
        )
        for row in run["top_offenders"]:
            lines.append(
                f"| {row['date']} | `{row['cid']}` | {row['agent']} | {row['repo']} | {row['steps']} | {_fmt_tok(row['peak_tokens'])} |"
            )

    return "\n".join(lines) + "\n"


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Read-only local telemetry CLI for milestone-flow sessions & repos.")
    ap.add_argument(
        "--cli-dir",
        default=str(Path.home() / ".gemini" / "antigravity-cli"),
        help="Antigravity CLI data directory (read strictly via temp copies).",
    )
    ap.add_argument(
        "--repos",
        nargs="*",
        default=None,
        help="Explicit git repository paths to scan (default: auto-discover from conversation workspaces).",
    )
    ap.add_argument("--since", default=None, help="Include activity on/after ISO date/datetime or relative duration (e.g. 14d).")
    ap.add_argument("--until", default=None, help="Include activity before ISO date/datetime.")
    ap.add_argument("--split-at", default=None, help="Split cohort comparison at ISO date/datetime.")
    ap.add_argument(
        "--compare-m27",
        action="store_true",
        help=f"Shortcut for --split-at {M27_MERGE_ISO} (pre- vs post-M27 comparison).",
    )
    ap.add_argument("--format", choices=("markdown", "json"), default="markdown", help="Output format.")
    ap.add_argument("--json", dest="as_json", action="store_true", help="Shorthand for --format json.")
    ap.add_argument("--include-tmp", action="store_true", help="Include throwaway /tmp workspaces.")
    ap.add_argument("--no-conv-db", action="store_true", help="Skip scanning per-conversation SQLite DBs.")
    ap.add_argument("--out", default="", help="Optional output file path.")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    split_at = args.split_at or (M27_MERGE_ISO if args.compare_m27 else None)
    try:
        report = build_report(
            Path(args.cli_dir).expanduser(),
            repos=[Path(r) for r in args.repos] if args.repos is not None else None,
            since=args.since,
            until=args.until,
            split_at=split_at,
            include_tmp=args.include_tmp,
            scan_conv_db=not args.no_conv_db,
        )
    except (ValueError, OSError) as err:
        print(f"telemetry: {err}", file=sys.stderr)
        return 1

    fmt = "json" if args.as_json else args.format
    rendered = (
        json.dumps(report, indent=2, ensure_ascii=False) + "\n"
        if fmt == "json"
        else format_markdown(report)
    )
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered, encoding="utf-8")
        print(f"Wrote {out_path}")
    else:
        sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
