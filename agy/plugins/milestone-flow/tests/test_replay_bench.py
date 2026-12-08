"""Unit tests for plugins/milestone-flow/scripts/replay_bench.py.

Strictly zero-LLM: uses mock `agy` executables, synthetic temp fixtures, and throwaway `$HOME` dirs.
Never invokes live `agy -p` or mutates `~/.gemini/` or external repos.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = PLUGIN_ROOT / "scripts"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import replay_bench as rb  # noqa: E402


SAMPLE_USAGE_JSON = json.dumps(
    {
        "conversation_id": "",
        "status": "SUCCESS",
        "command": {
            "name": "usage",
            "data": {
                "groups": [
                    {
                        "name": "Gemini Models",
                        "buckets": [
                            {
                                "id": "gemini-weekly",
                                "remaining_fraction": 0.945,
                                "reset_time": "2026-12-12T21:52:13Z",
                            },
                            {
                                "id": "gemini-5h",
                                "remaining_fraction": 0.8125,
                                "reset_time": "2026-12-06T02:52:13Z",
                            },
                        ],
                    }
                ]
            },
        },
    }
)


def _write_exec(path: Path, body: str) -> Path:
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def _build_synthetic_bench(root: Path) -> Path:
    """Create a self-contained 3-task synthetic replay benchmark inside `root`."""
    bench = root / "bench" / "replay"
    tasks_spec = [
        ("demo-div-guard", "demo-calc", "1111111"),
        ("demo-parse-edge", "demo-parser", "2222222"),
        ("demo-cache-key", "demo-cache", "3333333"),
    ]
    manifest_tasks = []
    for tid, repo_name, commit in tasks_spec:
        tdir = bench / "tasks" / tid
        (tdir / "workspace" / "pkg").mkdir(parents=True)
        (tdir / "grader").mkdir(parents=True)
        (tdir / "prompt.md").write_text(f"Fix the edge-case bug in `pkg/mod.py` for {tid}.\n", encoding="utf-8")
        (tdir / "workspace" / "pkg" / "__init__.py").write_text("", encoding="utf-8")
        (tdir / "workspace" / "pkg" / "mod.py").write_text(
            "def compute(x: int) -> int:\n    return x + 1\n",
            encoding="utf-8",
        )
        (tdir / "workspace" / "test_public.py").write_text(
            "import unittest\nfrom pkg.mod import compute\n\n"
            "class PublicTest(unittest.TestCase):\n"
            "    def test_positive(self):\n"
            "        self.assertEqual(compute(2), 3)\n\n"
            "if __name__ == '__main__':\n"
            "    unittest.main()\n",
            encoding="utf-8",
        )
        (tdir / "reference.patch").write_text(
            "--- a/pkg/mod.py\n"
            "+++ b/pkg/mod.py\n"
            "@@ -1,2 +1,4 @@\n"
            " def compute(x: int) -> int:\n"
            "+    if x < 0:\n"
            "+        return 0\n"
            "     return x + 1\n",
            encoding="utf-8",
        )
        (tdir / "grader" / "grade.py").write_text(
            "import os, sys\n"
            "sys.path.insert(0, os.environ['REPLAY_WORKSPACE'])\n"
            "from pkg.mod import compute\n"
            "assert compute(2) == 3\n"
            "assert compute(-5) == 0, f'expected 0, got {compute(-5)}'\n",
            encoding="utf-8",
        )
        manifest_tasks.append(
            {
                "id": tid,
                "source_repo": repo_name,
                "source_commit": commit,
                "language": "python",
                "bug_class": "edge_case",
                "test_cmd": [sys.executable, "-m", "unittest", "test_public.py"],
                "grader_cmd": [sys.executable, "{grader_dir}/grade.py"],
            }
        )
    (bench / "manifest.json").write_text(json.dumps({"tasks": manifest_tasks}, indent=2), encoding="utf-8")
    return bench


def _make_mock_agy(
    tmp: Path,
    *,
    version: str = "1.5.22",
    usage_json: str = SAMPLE_USAGE_JSON,
    mode: str = "forbid_p",
    log_path: Path | None = None,
    child_pid_file: Path | None = None,
) -> Path:
    """Create a deterministic mock `agy` executable for zero-LLM unit tests."""
    script = tmp / f"mock-agy-{mode}.py"
    log_s = str(log_path) if log_path else ""
    pid_s = str(child_pid_file) if child_pid_file else ""
    body = f"""#!{sys.executable}
import json, os, pathlib, subprocess, sys, time

args = sys.argv[1:]
log_p = {log_s!r}
pid_f = {pid_s!r}
if args == ["--version"]:
    print({version!r})
    raise SystemExit(0)
if args[:1] == ["usage"]:
    print({usage_json!r})
    raise SystemExit(0)

mode = {mode!r}
if mode == "forbid_p":
    if log_p:
        pathlib.Path(log_p).write_text("INVOKED_P:" + " ".join(args), encoding="utf-8")
    print("mock agy -p should not have been invoked", file=sys.stderr)
    raise SystemExit(99)

home = pathlib.Path(os.environ["HOME"])
plugin_dir = home / ".gemini" / "config" / "plugins" / "milestone-flow"
has_plugin = plugin_dir.is_dir()
marker = ""
if (plugin_dir / "ARM_MARKER.txt").is_file():
    marker = (plugin_dir / "ARM_MARKER.txt").read_text(encoding="utf-8").strip()

if log_p:
    rec = {{
        "home": str(home),
        "cwd": os.getcwd(),
        "has_plugin": has_plugin,
        "marker": marker,
        "has_grader_in_cwd": (pathlib.Path.cwd() / "grader").exists(),
        "has_ref_patch_in_cwd": (pathlib.Path.cwd() / "reference.patch").exists(),
    }}
    with open(log_p, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec) + "\\n")

cid = "mock-cid-" + ("mf" if has_plugin else "stock") + (("-" + marker) if marker else "")
print(json.dumps({{"event": "init", "conversation_id": cid, "init": {{"model": "gemini-4-neon-xhigh"}}}}), flush=True)

if mode == "over_steps":
    child = subprocess.Popen(["sleep", "60"])
    if pid_f:
        pathlib.Path(pid_f).write_text(str(child.pid), encoding="utf-8")
    for idx in range(1, 10):
        print(json.dumps({{"event": "step_update", "conversation_id": cid, "step_update": {{"step_index": idx, "step_type": "tool", "state": "DONE"}}}}), flush=True)
        time.sleep(0.05)
    time.sleep(60)
    raise SystemExit(0)

if mode == "over_tokens":
    child = subprocess.Popen(["sleep", "60"])
    if pid_f:
        pathlib.Path(pid_f).write_text(str(child.pid), encoding="utf-8")
    print(json.dumps({{
        "event": "step_update",
        "conversation_id": cid,
        "step_update": {{
            "step_index": 1,
            "step_type": "agent_response",
            "state": "DONE",
            "usage": {{"input_tokens": 4500, "output_tokens": 2000, "cache_read_tokens": 0, "total_tokens": 6500}},
        }},
    }}), flush=True)
    time.sleep(60)
    raise SystemExit(0)

if mode == "apply_on_plugin":
    should_fix = (marker == "after") if marker else has_plugin
    print(json.dumps({{
        "event": "step_update",
        "conversation_id": cid,
        "step_update": {{
            "step_index": 1,
            "step_type": "tool",
            "state": "DONE",
            "usage": {{"input_tokens": 1200, "output_tokens": 300, "cache_read_tokens": 4000, "total_tokens": 5500}},
        }},
    }}), flush=True)
    if should_fix:
        target = pathlib.Path.cwd() / "pkg" / "mod.py"
        if target.is_file():
            target.write_text(
                "def compute(x: int) -> int:\\n    if x < 0:\\n        return 0\\n    return x + 1\\n",
                encoding="utf-8",
            )
    print(json.dumps({{
        "event": "result",
        "conversation_id": cid,
        "result": {{
            "conversation_id": cid,
            "status": "SUCCESS",
            "usage": {{"input_tokens": 1200, "output_tokens": 300, "cache_read_tokens": 4000, "total_tokens": 5500}},
        }},
    }}), flush=True)
    raise SystemExit(0)
"""
    return _write_exec(script, body)


class ReplayBenchFixtureTests(unittest.TestCase):
    def test_verify_fixtures_passes_on_synthetic_bench(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bench = _build_synthetic_bench(Path(td))
            res = rb.verify_fixtures(bench)
            self.assertTrue(res["ok"], f"verify_fixtures failed: {json.dumps(res, indent=2)}")
            self.assertEqual(res["task_count"], 3)
            self.assertEqual(set(res["repos_covered"]), {"demo-calc", "demo-parser", "demo-cache"})
            self.assertEqual(res["sanitization_hits"], [])
            for t in res["tasks"]:
                self.assertEqual(t["initial_public_rc"], 0, t)
                self.assertFalse(t["initial_grader_passed"], t)
                self.assertEqual(t["patch_apply_rc"], 0, t)
                self.assertEqual(t["patched_public_rc"], 0, t)
                self.assertTrue(t["patched_grader_passed"], t)

    def test_sanitization_scanner_detects_secrets_ips_and_pii(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "clean.txt").write_text(
                "TEST-NET 192.0.2.10, 198.51.100.1, 203.0.113.5, 127.0.0.1, user@example.com\n",
                encoding="utf-8",
            )
            self.assertEqual(rb.scan_bench_sanitization(root), [])
            (root / "dirty.txt").write_text(
                "api=" + "sk-" + "1234567890abcdef1234\n"
                "host=198.18.0.5\n"
                "path=/home/alice/src/demo\n"
                "mail=real@company.io\n",
                encoding="utf-8",
            )
            hits = rb.scan_bench_sanitization(root)
            joined = "\n".join(hits)
            self.assertIn("openai_or_secret_key", joined)
            self.assertIn("non-TEST-NET IPv4", joined)
            self.assertIn("user_home_path", joined)
            self.assertIn("non-example email domain", joined)


class ReplayBenchGuardrailTests(unittest.TestCase):
    def test_missing_or_invalid_caps_exit_nonzero_without_invoking_agy(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            bench = _build_synthetic_bench(tmp)
            log_p = tmp / "invoked.txt"
            mock_agy = _make_mock_agy(tmp, mode="forbid_p", log_path=log_p)
            invalid_arg_sets = [
                [],
                ["--tasks", "3", "--max-steps", "40"],
                ["--tasks", "3", "--max-tokens", "200000"],
                ["--max-steps", "40", "--max-tokens", "200000"],
                ["--tasks", "0", "--max-steps", "40", "--max-tokens", "200000"],
                ["--tasks", "-1", "--max-steps", "40", "--max-tokens", "200000"],
                ["--tasks", "3", "--max-steps", "0", "--max-tokens", "200000"],
                ["--tasks", "3", "--max-steps", "40", "--max-tokens", "-5"],
                ["--tasks", "1", "--task-ids", "demo-div-guard,demo-parse-edge", "--max-steps", "40", "--max-tokens", "200000"],
            ]
            for argv in invalid_arg_sets:
                rc = rb.main([*argv, "--bench-dir", str(bench), "--agy-bin", str(mock_agy), "--skip-usage-check"])
                self.assertNotEqual(rc, 0, f"expected non-zero for {argv}")
                self.assertFalse(log_p.exists(), f"agy -p was invoked on invalid args {argv}")

    def test_refuses_non_1_5_22_agy_version(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            bench = _build_synthetic_bench(tmp)
            log_p = tmp / "invoked.txt"
            mock_agy = _make_mock_agy(tmp, version="1.5.25", mode="forbid_p", log_path=log_p)
            rc = rb.main([
                "--bench-dir", str(bench),
                "--dry-run", "--tasks", "1", "--max-steps", "10", "--max-tokens", "50000",
                "--agy-bin", str(mock_agy), "--skip-usage-check",
            ])
            self.assertEqual(rc, 2)
            self.assertFalse(log_p.exists())

    def test_dry_run_outputs_plan_caps_and_usage_without_llm_calls(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            bench = _build_synthetic_bench(tmp)
            log_p = tmp / "invoked.txt"
            out_dir = tmp / "out"
            mock_agy = _make_mock_agy(tmp, mode="forbid_p", log_path=log_p)
            rc = rb.main([
                "--bench-dir", str(bench),
                "--dry-run", "--tasks", "3", "--max-steps", "40", "--max-tokens", "200000",
                "--agy-bin", str(mock_agy), "--out", str(out_dir),
            ])
            self.assertEqual(rc, 0)
            self.assertFalse(log_p.exists())
            rep = json.loads((out_dir / "replay-report.json").read_text(encoding="utf-8"))
            md = (out_dir / "replay-report.md").read_text(encoding="utf-8")
            self.assertTrue(rep["dry_run"])
            self.assertEqual(rep["agy_version"], "1.5.22")
            self.assertEqual(len(rep["selected_tasks"]), 3)
            self.assertEqual(rep["caps"]["max_steps"], 40)
            self.assertEqual(rep["caps"]["max_tokens"], 200000)
            self.assertTrue(rep["usage_before"]["ok"])
            self.assertAlmostEqual(rep["usage_before"]["gemini_weekly_remaining_pct"], 94.5, places=2)
            self.assertIn("/usage", md)
            self.assertIn("94.50%", md)

    def test_min_weekly_remaining_refuses_live_run(self) -> None:
        low_usage = SAMPLE_USAGE_JSON.replace("0.945", "0.12")
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            bench = _build_synthetic_bench(tmp)
            log_p = tmp / "invoked.txt"
            mock_agy = _make_mock_agy(tmp, usage_json=low_usage, mode="forbid_p", log_path=log_p)
            rc = rb.main([
                "--bench-dir", str(bench),
                "--tasks", "1", "--max-steps", "10", "--max-tokens", "50000",
                "--min-weekly-remaining", "20", "--agy-bin", str(mock_agy),
            ])
            self.assertEqual(rc, 3)
            self.assertFalse(log_p.exists())

    def test_parse_usage_json_handles_spinner_prefix(self) -> None:
        parsed = rb.parse_usage_json("Fetching usage...\n" + SAMPLE_USAGE_JSON)
        self.assertTrue(parsed["ok"])
        self.assertAlmostEqual(parsed["gemini_weekly_remaining_pct"], 94.5, places=2)
        self.assertAlmostEqual(parsed["gemini_5h_remaining_pct"], 81.25, places=2)


class ReplayBenchExecutionTests(unittest.TestCase):
    def test_stock_vs_milestone_flow_and_before_after_arms(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            bench = _build_synthetic_bench(tmp)
            log_p = tmp / "runs.jsonl"
            out_dir = tmp / "out-stock-mf"
            mock_agy = _make_mock_agy(tmp, mode="apply_on_plugin", log_path=log_p)

            rc = rb.main([
                "--bench-dir", str(bench),
                "--tasks", "1",
                "--task-ids", "demo-div-guard",
                "--max-steps", "20",
                "--max-tokens", "100000",
                "--arms", "stock,milestone-flow",
                "--agy-bin", str(mock_agy),
                "--out", str(out_dir),
            ])
            self.assertEqual(rc, 0)
            rep = json.loads((out_dir / "replay-report.json").read_text(encoding="utf-8"))
            by_arm = {r["arm"]: r for r in rep["runs"]}
            self.assertFalse(by_arm["stock"]["grader_passed"])
            self.assertTrue(by_arm["milestone-flow"]["grader_passed"])

            before_dir = tmp / "plugin-before"
            after_dir = tmp / "plugin-after"
            shutil.copytree(PLUGIN_ROOT, before_dir, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            shutil.copytree(PLUGIN_ROOT, after_dir, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            (before_dir / "ARM_MARKER.txt").write_text("before", encoding="utf-8")
            (after_dir / "ARM_MARKER.txt").write_text("after", encoding="utf-8")

            out_ba = tmp / "out-before-after"
            rc2 = rb.main([
                "--bench-dir", str(bench),
                "--tasks", "1",
                "--task-ids", "demo-div-guard",
                "--max-steps", "20",
                "--max-tokens", "100000",
                "--plugin-arm", f"before={before_dir}",
                "--plugin-arm", f"after={after_dir}",
                "--agy-bin", str(mock_agy),
                "--out", str(out_ba),
            ])
            self.assertEqual(rc2, 0)
            rep2 = json.loads((out_ba / "replay-report.json").read_text(encoding="utf-8"))
            by_arm2 = {r["arm"]: r for r in rep2["runs"]}
            self.assertFalse(by_arm2["before"]["grader_passed"])
            self.assertTrue(by_arm2["after"]["grader_passed"])

    def test_git_ref_arm_staging_extracts_plugin_readonly(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            fake_repo = tmp / "toolkit-repo"
            (fake_repo / "plugins" / "milestone-flow" / "scripts").mkdir(parents=True)
            (fake_repo / "plugins" / "milestone-flow" / "hooks.json").write_text("{}", encoding="utf-8")
            (fake_repo / "plugins" / "milestone-flow" / "scripts" / "telemetry.py").write_text("# ok\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(fake_repo), "init", "-q", "-b", "main"], check=True)
            subprocess.run(["git", "-C", str(fake_repo), "add", "-A"], check=True)
            subprocess.run(
                ["git", "-C", str(fake_repo), "-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-qm", "init"],
                check=True,
            )
            iso_home = tmp / "home"
            arm = rb.parse_arm_spec("snap=git:main")
            rb.stage_isolated_home(iso_home, arm, git_repo=fake_repo)
            staged = iso_home / ".gemini" / "config" / "plugins" / "milestone-flow"
            self.assertTrue((staged / "hooks.json").is_file())
            self.assertTrue((staged / "scripts" / "telemetry.py").is_file())

    def test_realtime_process_group_termination_on_max_steps_and_max_tokens(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            bench = _build_synthetic_bench(tmp)
            manifest = rb.load_manifest(bench)
            task = manifest["tasks"][0]
            task_dir = bench / "tasks" / task["id"]
            arm = rb.parse_arm_spec("stock")

            pid_a = tmp / "child_a.pid"
            mock_steps = _make_mock_agy(tmp, mode="over_steps", child_pid_file=pid_a)
            t0 = time.monotonic()
            res_a = rb.run_task_arm(
                task, task_dir, arm,
                agy_bin=str(mock_steps), model="gemini-4-neon-xhigh", effort="xhigh",
                max_steps=2, max_tokens=100_000, token_metric="uncached", timeout=30,
            )
            self.assertEqual(res_a["terminated_reason"], "max_steps")
            self.assertFalse(res_a["cap_compliant"])
            self.assertLess(time.monotonic() - t0, 10.0)
            if pid_a.is_file():
                cpid = int(pid_a.read_text(encoding="utf-8").strip())
                time.sleep(0.1)
                with self.assertRaises(ProcessLookupError):
                    os.kill(cpid, 0)

            pid_b = tmp / "child_b.pid"
            mock_tok = _make_mock_agy(tmp, mode="over_tokens", child_pid_file=pid_b)
            t1 = time.monotonic()
            res_b = rb.run_task_arm(
                task, task_dir, arm,
                agy_bin=str(mock_tok), model="gemini-4-neon-xhigh", effort="xhigh",
                max_steps=20, max_tokens=5_000, token_metric="uncached", timeout=30,
            )
            self.assertEqual(res_b["terminated_reason"], "max_tokens")
            self.assertFalse(res_b["cap_compliant"])
            self.assertLess(time.monotonic() - t1, 10.0)
            if pid_b.is_file():
                cpid = int(pid_b.read_text(encoding="utf-8").strip())
                time.sleep(0.1)
                with self.assertRaises(ProcessLookupError):
                    os.kill(cpid, 0)

    def test_thinking_tokens_not_double_counted_with_output_tokens(self) -> None:
        tr = {"input_tokens": 41800, "cache_read_tokens": 69179, "output_tokens": 26763, "thinking_tokens": 0}
        res_u = {
            "input_tokens": 41800,
            "cache_read_tokens": 69179,
            "output_tokens": 26763,
            "thinking_tokens": 25625,
            "total_tokens": 68563,
        }
        merged = rb._merge_token_counts({}, tr, res_u)
        self.assertEqual(merged["uncached_output_tokens"], 68563)
        self.assertEqual(merged["total_tokens"], 137742)
        self.assertEqual(rb._budget_tokens(merged, "uncached"), 68563)
        self.assertEqual(rb._budget_tokens(merged, "total"), 137742)

    def test_usage_failure_fails_closed_for_live_runs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            bench = _build_synthetic_bench(tmp)
            log_p = tmp / "invoked.txt"
            mock_bin = _write_exec(
                tmp / "mock-agy-usage-fail.py",
                f"""#!{sys.executable}
import pathlib, sys
args = sys.argv[1:]
if args == ["--version"]:
    print("1.5.22"); raise SystemExit(0)
if args[:1] == ["usage"]:
    print("network error", file=sys.stderr); raise SystemExit(1)
pathlib.Path({str(log_p)!r}).write_text("INVOKED_P", encoding="utf-8")
raise SystemExit(99)
""",
            )
            rc = rb.main([
                "--bench-dir", str(bench),
                "--tasks", "1", "--max-steps", "10", "--max-tokens", "50000",
                "--agy-bin", str(mock_bin),
            ])
            self.assertEqual(rc, 3)
            self.assertFalse(log_p.exists())


if __name__ == "__main__":
    unittest.main()
