import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
SCRIPT = SCRIPTS_DIR / "trace_miner.py"
sys.path.insert(0, str(SCRIPTS_DIR))

import skill_queue as sq  # noqa: E402
import trace_miner as tm  # noqa: E402


def git(repo: Path, *args: str, date_iso: str = "2026-12-05T10:00:00Z") -> None:
    env = {**os.environ, "GIT_AUTHOR_DATE": date_iso, "GIT_COMMITTER_DATE": date_iso}
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=t@t", *args],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )


def build_miner_fixture(base: Path) -> tuple[Path, Path]:
    cli_dir = base / "antigravity-cli"
    brain = cli_dir / "brain"
    brain.mkdir(parents=True)

    # Throwaway git repo with 2 recurring UI post-merge fixes + 1 one-off logic fix.
    repo = base / "web-app"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "page.html").write_text("<h1>Hi</h1>\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat(ui): initial page", date_iso="2026-12-01T10:00:00Z")
    (repo / "page.html").write_text("<h1>Hi 2</h1>\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "fix(ui): mobile overflow on card grid", date_iso="2026-12-02T10:00:00Z")
    (repo / "style.css").write_text(".card { overflow: hidden; }\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "fix(ui): dark mode contrast on chart", date_iso="2026-12-03T10:00:00Z")
    (repo / "calc.py").write_text("def add(a, b): return a + b\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "fix(calc): single one-off rounding bug", date_iso="2026-12-04T10:00:00Z")

    ws_uri = json.dumps([f"file://{repo}"])
    db = cli_dir / "conversation_summaries.db"
    conn = sqlite3.connect(db)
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
    conn.executemany(
        "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            ("conv-1", "Run 1", 60, "2026-12-02 12:00:00+00:00", ws_uri, "self", "root", 1, 0),
            ("conv-2", "Run 2", 65, "2026-12-03 12:00:00+00:00", ws_uri, "self", "root", 1, 0),
            ("conv-fluke", "Fluke", 20, "2026-12-04 12:00:00+00:00", ws_uri, "self", "root", 1, 0),
        ],
    )
    conn.commit()
    conn.close()

    def write_tr(cid: str, events: list[dict]) -> None:
        tr = brain / cid / ".system_generated" / "logs" / "transcript.jsonl"
        tr.parent.mkdir(parents=True, exist_ok=True)
        tr.write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")

    # Two recurring trajectories with:
    # - 3-step pytest ModuleNotFoundError streak
    # - 2 edit_file stale/unread misses
    # - 2 truncated pytest outputs
    # - high-context (>=400K) cache sink with unbounded reads
    for cid in ("conv-1", "conv-2"):
        write_tr(
            cid,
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
                        {"name": "edit_file", "args": {"Path": json.dumps("calc.py")}},
                        {"name": "edit_file", "args": {"Path": json.dumps("calc.py")}},
                        {"name": "read_file", "args": {"Path": json.dumps("a.py")}},
                        {"name": "read_file", "args": {"Path": json.dumps("b.py")}},
                        {"name": "read_file", "args": {"Path": json.dumps("c.py")}},
                        {"name": "read_file", "args": {"Path": json.dumps("d.py")}},
                        {"name": "read_file", "args": {"Path": json.dumps("e.py")}},
                    ],
                },
                {
                    "step_index": 2,
                    "type": "GENERIC",
                    "status": "DONE",
                    "content": "The tool's output was truncated due to being too long.\nCommand exited with code 1.\nModuleNotFoundError: foo",
                    "truncated_fields": ["content"],
                },
                {
                    "step_index": 3,
                    "type": "GENERIC",
                    "status": "DONE",
                    "content": "<truncated 12000 of 90000 bytes>\nCommand exited with code 1.\nModuleNotFoundError: foo",
                    "truncated_fields": ["content"],
                },
                {"step_index": 4, "type": "GENERIC", "status": "DONE", "content": "Command exited with code 1.\nModuleNotFoundError: foo"},
                {"step_index": 5, "type": "GENERIC", "status": "ERROR", "error": "target content not found in the file", "content": "err"},
                {"step_index": 6, "type": "GENERIC", "status": "ERROR", "error": "target content not found in the file", "content": "err"},
                {"step_index": 20, "type": "PLANNER_RESPONSE", "input_tokens": 15000, "cache_read_tokens": 410000},
                {"step_index": 21, "type": "CHECKPOINT", "source": "SYSTEM"},
                {"step_index": 22, "type": "PLANNER_RESPONSE", "input_tokens": 60000, "cache_read_tokens": 0},
            ],
        )

    # One-off fluke (single curl streak): must be filtered out by min_occurrences=2!
    write_tr(
        "conv-fluke",
        [
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "input_tokens": 5000,
                "cache_read_tokens": 0,
                "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": json.dumps("curl http://127.0.0.1:1")}},
                    {"name": "run_command", "args": {"CommandLine": json.dumps("curl http://127.0.0.1:1")}},
                    {"name": "run_command", "args": {"CommandLine": json.dumps("curl http://127.0.0.1:1")}},
                ],
            },
            {"step_index": 2, "type": "GENERIC", "status": "DONE", "content": "Command exited with code 7.\nConnection refused"},
            {"step_index": 3, "type": "GENERIC", "status": "DONE", "content": "Command exited with code 7.\nConnection refused"},
            {"step_index": 4, "type": "GENERIC", "status": "DONE", "content": "Command exited with code 7.\nConnection refused"},
        ],
    )
    return cli_dir, repo


class TraceMinerTest(unittest.TestCase):
    def test_mines_all_four_families_regularizes_and_stages_strictly_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cli_dir, repo = build_miner_fixture(base)
            qfile = base / "queue.jsonl"
            db_mtime_before = (cli_dir / "conversation_summaries.db").stat().st_mtime_ns

            # Dry-run preview does not write queue or mutate DB.
            res = tm.mine_proposals(
                cli_dir,
                repos=[repo],
                min_occurrences=2,
                max_proposals=10,
                include_tmp=True,
                qfile=qfile,
            )
            self.assertEqual((cli_dir / "conversation_summaries.db").stat().st_mtime_ns, db_mtime_before)
            self.assertFalse(qfile.exists())

            sigs = {p["signature"] for p in res["proposals"]}
            self.assertIn("post_merge_fix:ui_frontend", sigs)
            self.assertIn("cmd_fail_streak:pytest:module_not_found", sigs)
            self.assertIn("edit_file_miss:unread_target", sigs)
            self.assertIn("truncation_sink:pytest", sigs)
            self.assertIn("cache_sink:unbounded_reads", sigs)
            # One-off flukes filtered out by regularization (min_occurrences=2).
            self.assertNotIn("cmd_fail_streak:http:connection_error", sigs)
            self.assertNotIn("post_merge_fix:logic_regression", sigs)

            # Every proposal is check-backed with SIM rationale & evidence.
            for p in res["proposals"]:
                self.assertTrue(p["fact"])
                self.assertTrue(p["check"])
                self.assertTrue(p["rationale"])
                self.assertTrue(p["evidence"])
                self.assertGreaterEqual(p["occurrences"], 2)

            # Respects --max-proposals cap.
            capped = tm.mine_proposals(cli_dir, repos=[repo], min_occurrences=2, max_proposals=2, include_tmp=True)
            self.assertEqual(len(capped["proposals"]), 2)
            self.assertGreaterEqual(capped["regularization"]["total_candidates_before_cap"], 5)

            # Stage via CLI: writes pending trace_miner entries, never touches repo files.
            proc = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "--cli-dir",
                    str(cli_dir),
                    "--repos",
                    str(repo),
                    "--min-occurrences",
                    "2",
                    "--max-proposals",
                    "5",
                    "--include-tmp",
                    "--stage",
                    "--queue",
                    str(qfile),
                    "--json",
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            payload = json.loads(proc.stdout)
            self.assertEqual(len(payload["staging"]["staged"]), 5)
            self.assertEqual(len(payload["staging"]["skipped"]), 0)

            queued = sq.load_entries(qfile)
            self.assertEqual(len(queued), 5)
            self.assertTrue(all(e["status"] == "pending" for e in queued))
            self.assertTrue(all(e["source"] == "trace_miner" for e in queued))
            self.assertTrue(all(e["check"] and e["rationale"] and e["signature"] for e in queued))

            # Re-running --stage deduplicates cleanly (0 new entries).
            proc2 = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "--cli-dir",
                    str(cli_dir),
                    "--repos",
                    str(repo),
                    "--min-occurrences",
                    "2",
                    "--max-proposals",
                    "5",
                    "--include-tmp",
                    "--stage",
                    "--queue",
                    str(qfile),
                    "--json",
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            payload2 = json.loads(proc2.stdout)
            self.assertEqual(len(payload2["staging"]["staged"]), 0)
            self.assertEqual(len(payload2["staging"]["skipped"]), 5)

            # Dismissing an entry prevents trace_miner from re-staging it.
            sq.dismiss_entries([queued[0]["id"]], reason="not needed", qfile=qfile)
            st3 = tm.stage_proposals(res["proposals"], qfile=qfile)
            self.assertEqual(len(st3["staged"]), 0)
            self.assertEqual(len(sq.list_entries(status="pending", qfile=qfile)), 4)

            # Idempotent staging when total_candidates > max_proposals: repeated runs must NOT creep past cap!
            q_cap = base / "queue_capped.jsonl"
            for expected_staged, expected_total in ((2, 2), (0, 2), (0, 2)):
                p_cap = subprocess.run(
                    [
                        sys.executable,
                        str(SCRIPT),
                        "--cli-dir",
                        str(cli_dir),
                        "--repos",
                        str(repo),
                        "--min-occurrences",
                        "2",
                        "--max-proposals",
                        "2",
                        "--include-tmp",
                        "--stage",
                        "--queue",
                        str(q_cap),
                        "--json",
                    ],
                    capture_output=True,
                    text=True,
                    check=True,
                )
                cap_data = json.loads(p_cap.stdout)
                self.assertEqual(len(cap_data["staging"]["staged"]), expected_staged)
                self.assertEqual(len(sq.load_entries(q_cap)), expected_total)


if __name__ == "__main__":
    unittest.main()
