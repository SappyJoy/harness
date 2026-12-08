import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
SCRIPT = SCRIPTS_DIR / "telemetry.py"
sys.path.insert(0, str(SCRIPTS_DIR))

import telemetry as tm  # noqa: E402


def git(repo: Path, *args: str, date_iso: str | None = None) -> str:
    env = {**os.environ}
    if date_iso:
        env["GIT_AUTHOR_DATE"] = date_iso
        env["GIT_COMMITTER_DATE"] = date_iso
    r = subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=t@t", *args],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    return r.stdout.strip()


def create_fixture_cli_and_repo(base: Path) -> tuple[Path, Path]:
    """Create a realistic throwaway agy CLI dir (SQLite DBs + transcripts) and git repo."""
    cli_dir = base / "antigravity-cli"
    brain = cli_dir / "brain"
    convs_dir = cli_dir / "conversations"
    brain.mkdir(parents=True)
    convs_dir.mkdir(parents=True)

    # Create a throwaway git repo with pre-M27 and post-M27 commits (including post-merge fix:).
    repo = base / "my-app"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "app.py").write_text("v = 1\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat(app): initial M1", date_iso="2026-12-01T10:00:00Z")
    (repo / "app.py").write_text("v = 2\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "fix(app): catch edge case", date_iso="2026-12-02T10:00:00Z")
    (repo / "README.md").write_text("# Doc\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "docs(roadmap): update", date_iso="2026-12-03T10:00:00Z")
    # Post-M27 commits (>= 2026-12-06T00:02:07Z)
    (repo / "app.py").write_text("v = 3\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat(app): add M2", date_iso="2026-12-06T01:00:00Z")
    (repo / "app.py").write_text("v = 4\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat(app): add M3", date_iso="2026-12-06T02:00:00Z")

    # Build conversation_summaries.db
    ws_uri = json.dumps([f"file://{repo}"])
    summary_db = cli_dir / "conversation_summaries.db"
    conn = sqlite3.connect(summary_db)
    conn.execute(
        """CREATE TABLE conversation_summaries (
            conversation_id TEXT PRIMARY KEY,
            title TEXT,
            step_count INTEGER,
            last_modified_time TEXT,
            workspace_uris TEXT,
            agent_name TEXT,
            parent_conversation_id TEXT,
            nesting_depth INTEGER,
            killed INTEGER
        )"""
    )
    rows = [
        ("orch-pre", "Main pre", 20, "2026-12-02 10:00:00+00:00", ws_uri, "", "", 0, 0),
        ("worker-pre", "Run M1", 180, "2026-12-02 11:00:00+00:00", ws_uri, "self", "orch-pre", 1, 0),
        ("rev-pre-1", "Review M1", 15, "2026-12-02 11:30:00+00:00", ws_uri, "milestone-reviewer", "worker-pre", 2, 0),
        ("eval-plan-pre", "Plan M1", 10, "2026-12-02 10:15:00+00:00", ws_uri, "milestone-evaluator", "worker-pre", 2, 0),
        ("eval-gate-pre", "Check M1", 12, "2026-12-02 11:45:00+00:00", ws_uri, "milestone-evaluator", "worker-pre", 2, 0),
        ("worker-post", "Run M2", 40, "2026-12-06 01:30:00+00:00", ws_uri, "self", "orch-pre", 1, 0),
        ("rev-post-1", "Review M2", 12, "2026-12-06 01:45:00+00:00", ws_uri, "milestone-reviewer", "worker-post", 2, 0),
    ]
    conn.executemany("INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
    conn.commit()
    conn.close()

    # Build per-conversation SQLite DB for worker-pre with 2 error steps.
    cdb = convs_dir / "worker-pre.db"
    c2 = sqlite3.connect(cdb)
    c2.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_type INTEGER, status INTEGER, error_details BLOB)")
    c2.executemany(
        "INSERT INTO steps VALUES (?, ?, ?, ?)",
        [(0, 15, 3, None), (1, 132, 7, b"boom"), (2, 132, 7, b"fail")],
    )
    c2.commit()
    c2.close()

    def write_tr(cid: str, events: list[dict]) -> None:
        tr = brain / cid / ".system_generated" / "logs" / "transcript.jsonl"
        tr.parent.mkdir(parents=True, exist_ok=True)
        tr.write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")

    # worker-pre: runaway (>150 steps, >=400K ctx), 1 KV-cache drop via CHECKPOINT,
    # 3-command fail streak, 1 sleep poll, 1 edit_file miss, 1 truncated output.
    write_tr(
        "worker-pre",
        [
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "input_tokens": 20000,
                "cache_read_tokens": 0,
                "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": json.dumps("pytest -q")}},
                    {"name": "run_command", "args": {"CommandLine": json.dumps("pytest -q")}},
                    {"name": "run_command", "args": {"CommandLine": json.dumps("pytest -q")}},
                    {"name": "run_command", "args": {"CommandLine": json.dumps("sleep 15")}},
                    {"name": "edit_file", "args": {"Path": json.dumps("app.py")}},
                ],
            },
            {"step_index": 2, "type": "GENERIC", "status": "DONE", "content": "Command exited with code 1.\nerr"},
            {
                "step_index": 3,
                "type": "GENERIC",
                "status": "DONE",
                "content": "The tool's output was truncated due to being too long.\nCommand exited with code 1.\nerr",
                "truncated_fields": ["content"],
            },
            {"step_index": 4, "type": "GENERIC", "status": "DONE", "content": "Command exited with code 2.\nerr", "truncated_fields": ["content"]},
            {"step_index": 5, "type": "GENERIC", "status": "DONE", "content": "Command exited with code 0.\nok"},
            {"step_index": 6, "type": "GENERIC", "status": "ERROR", "error": "target content not found in the file", "content": "err"},
            {
                "step_index": 120,
                "type": "PLANNER_RESPONSE",
                "input_tokens": 15000,
                "cache_read_tokens": 410000,
            },
            {"step_index": 121, "type": "CHECKPOINT", "source": "SYSTEM"},
            {
                "step_index": 180,
                "type": "PLANNER_RESPONSE",
                "input_tokens": 30000,
                "cache_read_tokens": 0,
            },
        ],
    )

    # worker-post: clean warm run (no drops, no runaway, 0 fail streaks).
    write_tr(
        "worker-post",
        [
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "input_tokens": 15000,
                "cache_read_tokens": 0,
                "tool_calls": [{"name": "run_command", "args": {"CommandLine": json.dumps("python3 -m unittest")}}],
            },
            {"step_index": 2, "type": "GENERIC", "status": "DONE", "content": "Command exited with code 0.\nOK"},
            {"step_index": 40, "type": "PLANNER_RESPONSE", "input_tokens": 2000, "cache_read_tokens": 45000},
        ],
    )

    # rev-pre-1: caught 1 high-severity bug
    write_tr(
        "rev-pre-1",
        [
            {
                "step_index": 5,
                "type": "PLANNER_RESPONSE",
                "input_tokens": 5000,
                "cache_read_tokens": 0,
                "tool_calls": [
                    {
                        "name": "send_message",
                        "args": {"Message": json.dumps("Found 1 high-severity bug in app.py: missing None check.")},
                    }
                ],
            }
        ],
    )
    # rev-post-1: clean ("No bugs found.")
    write_tr(
        "rev-post-1",
        [
            {
                "step_index": 5,
                "type": "PLANNER_RESPONSE",
                "input_tokens": 5000,
                "cache_read_tokens": 0,
                "tool_calls": [
                    {"name": "send_message", "args": {"Message": json.dumps("No bugs found.\nInspected app.py.")}}
                ],
            }
        ],
    )

    # eval-plan-pre: tightened 1 Result line
    write_tr(
        "eval-plan-pre",
        [
            {"step_index": 0, "type": "USER_INPUT", "content": "Plan checks for M1"},
            {
                "step_index": 4,
                "type": "PLANNER_RESPONSE",
                "input_tokens": 4000,
                "cache_read_tokens": 0,
                "tool_calls": [
                    {
                        "name": "send_message",
                        "args": {
                            "Message": json.dumps(
                                "| Result line | Planned check | Needs |\n"
                                "|---|---|---|\n"
                                "| Fast startup | benchmark | define exact ms limit |"
                            )
                        },
                    }
                ],
            },
        ],
    )
    # eval-gate-pre: caught 1 fail row
    write_tr(
        "eval-gate-pre",
        [
            {
                "step_index": 6,
                "type": "PLANNER_RESPONSE",
                "input_tokens": 4000,
                "cache_read_tokens": 0,
                "tool_calls": [
                    {
                        "name": "send_message",
                        "args": {
                            "Message": json.dumps(
                                "| Result line | Planned check | Verdict | Command | Output |\n"
                                "|---|---|---|---|---|\n"
                                "| Edge case | unittest | fail | unittest | AssertionError |\n"
                                "Log claims the diff does not support: none"
                            )
                        },
                    }
                ],
            }
        ],
    )
    return cli_dir, repo


class TelemetryTest(unittest.TestCase):
    def test_full_metrics_and_pre_vs_post_m27_comparison_without_mutating_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cli_dir, repo = create_fixture_cli_and_repo(base)

            # Record mtimes before running to prove strictly read-only behavior.
            summary_db = cli_dir / "conversation_summaries.db"
            conv_db = cli_dir / "conversations" / "worker-pre.db"
            mtime_before = (summary_db.stat().st_mtime_ns, conv_db.stat().st_mtime_ns)

            report = tm.build_report(
                cli_dir,
                repos=[repo],
                split_at=tm.M27_MERGE_ISO,
                include_tmp=True,
            )

            mtime_after = (summary_db.stat().st_mtime_ns, conv_db.stat().st_mtime_ns)
            self.assertEqual(mtime_before, mtime_after)
            self.assertFalse((cli_dir / "conversation_summaries.db-wal").exists())

            ov = report["overall"]
            self.assertEqual(ov["conversations"]["total"], 7)
            self.assertEqual(ov["conversations"]["workers"], 2)
            # Git: 5 main commits (1 docs, 4 non-doc, 1 fix -> 25.0%)
            self.assertEqual(ov["git"]["main_commits"], 5)
            self.assertEqual(ov["git"]["non_doc_main_commits"], 4)
            self.assertEqual(ov["git"]["post_merge_fix_commits"], 1)
            self.assertEqual(ov["git"]["post_merge_fix_rate_pct"], 25.0)
            # Reviewer: 1 caught, 1 clean -> 50.0%
            self.assertEqual(ov["reviewer"]["caught"], 1)
            self.assertEqual(ov["reviewer"]["clean"], 1)
            self.assertEqual(ov["reviewer"]["catch_rate_pct"], 50.0)
            # Evaluator: 1/1 plan tightened (100%), 1/1 gate caught (100%)
            self.assertEqual(ov["evaluator"]["plan_tightened"], 1)
            self.assertEqual(ov["evaluator"]["gate_caught"], 1)
            # KV-cache: 1 drop burning 30,000 uncached tokens; 1 auto compaction
            self.assertEqual(ov["kv_cache"]["kv_cache_drops"], 1)
            self.assertEqual(ov["kv_cache"]["kv_cache_drop_uncached_tokens"], 30000)
            self.assertEqual(ov["kv_cache"]["auto_compactions"], 1)
            # Runaway: 1 of 2 workers (>150 steps and >=400K ctx)
            self.assertEqual(ov["runaway"]["steps_gt_150"], 1)
            self.assertEqual(ov["runaway"]["context_ge_400k"], 1)
            self.assertEqual(ov["runaway"]["either"], 1)
            # Commands: 5 total (3 nonzero -> 1 fail streak >=3), 1 sleep poll, 1 edit miss, 1 truncated, 2 conv DB errors
            self.assertEqual(ov["commands"]["run_command_total"], 5)
            self.assertEqual(ov["commands"]["run_command_nonzero"], 3)
            self.assertEqual(ov["commands"]["command_fail_streaks_ge3"], 1)
            self.assertEqual(ov["commands"]["max_command_fail_streak"], 3)
            self.assertEqual(ov["commands"]["sleep_poll_commands"], 1)
            self.assertEqual(ov["commands"]["edit_file_misses"], 1)
            self.assertEqual(ov["commands"]["truncated_tool_outputs"], 1)
            self.assertEqual(ov["commands"]["conv_db_error_steps"], 2)

            # Cohort comparison: pre-M27 has 50% fix rate (1/2 non-doc), post-M27 has 0% (0/2 non-doc)
            cmp = report["comparison"]
            self.assertEqual(cmp["before"]["git"]["post_merge_fix_rate_pct"], 50.0)
            self.assertEqual(cmp["after"]["git"]["post_merge_fix_rate_pct"], 0.0)
            self.assertEqual(cmp["deltas"]["post_merge_fix_rate_pp"], -50.0)
            self.assertEqual(cmp["before"]["runaway"]["either"], 1)
            self.assertEqual(cmp["after"]["runaway"]["either"], 0)

            md = tm.format_markdown(report)
            self.assertIn("## Cohort Comparison", md)
            self.assertIn("Post-merge `fix:` rate", md)
            self.assertIn("KV-cache drop uncached %", md)
            self.assertIn("Top Runaway Worker Runs", md)

    def test_cli_json_and_since_filter(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cli_dir, repo = create_fixture_cli_and_repo(base)
            proc = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "--cli-dir",
                    str(cli_dir),
                    "--repos",
                    str(repo),
                    "--since",
                    "2026-12-06T00:00:00Z",
                    "--compare-m27",
                    "--include-tmp",
                    "--json",
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            data = json.loads(proc.stdout)
            self.assertEqual(data["overall"]["conversations"]["total"], 2)
            self.assertEqual(data["overall"]["git"]["main_commits"], 2)
            self.assertEqual(data["overall"]["git"]["post_merge_fix_commits"], 0)

    def test_verdict_classification_markdown_pipes_and_default_branch_isolation(self):
        # 1. Markdown table pipes inside backticks and escaped `\|` must not shift Needs/Verdict columns.
        plan_msg = (
            "| Result line | Planned check | Needs |\n"
            "|---|---|---|\n"
            "| CLI mode | run `cli --mode dev\\|holdout` and `a | cmp -s` | nothing |\n"
        )
        self.assertEqual(tm.classify_evaluator_message(plan_msg), ("plan", False))

        # 2. Evaluator gate report with "none (minor note)" is NOT a catch,
        #    while bulleted unsupported log claims MUST be counted as a catch.
        gate_msg = (
            "| Result line | Planned check | Verdict | Command | Output |\n"
            "|---|---|---|---|---|\n"
            "| Works | `cmd | grep ok` | pass | cmd | ok |\n\n"
            "Log claims the diff does not support: none (minor wording note only)."
        )
        self.assertEqual(tm.classify_evaluator_message(gate_msg), ("gate", False))

        gate_bullet_catch = (
            "| Result line | Planned check | Verdict | Command | Output |\n"
            "|---|---|---|---|---|\n"
            "| Works | unittest | pass | unittest | ok |\n\n"
            "Log claims the diff does not support:\n"
            "- Log says REVIEW.md was written, but file is missing."
        )
        self.assertEqual(tm.classify_evaluator_message(gate_bullet_catch), ("gate", True))

        # 3. Reviewer clean verdicts (plain, bold, 0 bugs) vs findings with subset clean note.
        rev_msg = (
            "Reviewed M28 diff main...abc123.\n"
            "Files inspected:\n- a.py\n- b.py\n- c.py\n- d.py\n"
            "Verdict: No bugs found."
        )
        self.assertEqual(tm.classify_reviewer_message(rev_msg), "clean")

        rev_bold1 = "Reviewed diff.\nFiles:\n- a.py\n- b.py\n- c.py\n**Verdict:** No bugs found."
        rev_bold2 = "Reviewed diff.\nFiles:\n- a.py\n- b.py\n- c.py\n**Verdict**: No bugs found.\nChecked bug fixes in test_bug.py."
        rev_zero = "Reviewed diff.\nFound 0 bugs; no bugs found."
        rev_subset = "### Findings\n1. **Bug in bar.py:42**: crashes on None.\nNo bugs found in baz.py."
        self.assertEqual(tm.classify_reviewer_message(rev_bold1), "clean")
        self.assertEqual(tm.classify_reviewer_message(rev_bold2), "clean")
        self.assertEqual(tm.classify_reviewer_message(rev_zero), "clean")
        self.assertEqual(tm.classify_reviewer_message(rev_subset), "caught")

        # 4. Unmerged WIP feature branch `fix:` commits must NOT pollute main post-merge metrics.
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "wip-app"
            repo.mkdir()
            git(repo, "init", "-q", "-b", "main")
            (repo / "x.py").write_text("X = 1\n", encoding="utf-8")
            git(repo, "add", "-A")
            git(repo, "commit", "-qm", "feat: init", date_iso="2026-12-05T10:00:00Z")
            git(repo, "checkout", "-qb", "feat/wip")
            (repo / "x.py").write_text("X = 2\n", encoding="utf-8")
            git(repo, "add", "-A")
            git(repo, "commit", "-qm", "fix: unmerged wip fix 1", date_iso="2026-12-05T11:00:00Z")
            (repo / "x.py").write_text("X = 3\n", encoding="utf-8")
            git(repo, "add", "-A")
            git(repo, "commit", "-qm", "fix: unmerged wip fix 2", date_iso="2026-12-05T12:00:00Z")

            commits = tm.analyze_git_repos([repo])
            self.assertEqual(len(commits), 1)
            self.assertEqual(commits[0]["subject"], "feat: init")


if __name__ == "__main__":
    unittest.main()
