import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
SCRIPT = SCRIPTS_DIR / "command_guard.py"
sys.path.insert(0, str(SCRIPTS_DIR))

import command_guard as cg  # noqa: E402
import suites  # noqa: E402


def git(root: Path, *args: str) -> str:
    r = subprocess.run(
        ["git", "-C", str(root), "-c", "user.name=Test", "-c", "user.email=t@t", *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return r.stdout.strip()


def make_mf_repo(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-q", "-b", "main")
    (root / ".agent" / "milestones").mkdir(parents=True)
    (root / "ROADMAP.md").write_text("# Demo\n", encoding="utf-8")
    (root / "README.md").write_text("# Demo\n", encoding="utf-8")
    (root / "app.py").write_text("X = 1\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "init")


class SleepPollGuardTest(unittest.TestCase):
    def test_blocks_raw_sleep_and_pgrep_polling_loops(self):
        blocked = [
            "sleep 10",
            "sleep 2",
            "sleep 1m",
            "sleep 5 && echo done",
            "sleep 3 && tail -n 20 /tmp/job.log",
            "sleep 2 && ps aux | grep train",
            "until ! pgrep -f train.py; do sleep 5; done",
            "until ! pgrep -f train.py; do :; done",
            "while kill -0 $PID 2>/dev/null; do sleep 1; done",
            "while true; do ls; sleep 1; done",
            "for i in $(seq 1 10); do curl -sf http://127.0.0.1:8000 && break; sleep 3; done",
            "bash -c 'sleep 30'",
            "sh -lc 'until ! pgrep -f worker; do sleep 2; done'",
            "cat <<< EOF\nsleep 30",
            "python3 -c 'x = 1 << n'\nsleep 60",
            "python3 -c '\nx = 1 << n\n'\nsleep 30",
            "echo $((1 << n))\nsleep 30",
            "# comment << EOF\nsleep 30",
        ]
        for cmd in blocked:
            reason = cg.detect_sleep_poll(cmd)
            self.assertIsNotNone(reason, f"expected block for: {cmd}")

    def test_allows_legitimate_short_startup_waits_and_quoted_text(self):
        allowed = [
            "python3 -m http.server 8123 & PID=$!; sleep 1; curl -sf http://127.0.0.1:8123/; kill $PID",
            "python3 srv.py & pid=$!; sleep 0.5 && curl -sf http://127.0.0.1:9000/health; kill $pid",
            "python3 srv.py & PID=$!; sleep 0.5 2>&1; curl -sf http://127.0.0.1:8000; kill $PID",
            "python3 srv.py & PID=$!; sleep 1 >/dev/null; curl -sf http://127.0.0.1:8000; kill $PID",
            "python3 srv.py & PID=$!; sleep 1 2>& 10; curl -sf http://127.0.0.1:8000; kill $PID",
            "for i in 1 2 3; do curl -sf http://127.0.0.1:8123 && break; sleep 0.3; done",
            'rg -n "sleep 5|until ! pgrep" plugins/',
            'git commit -m "feat: block sleep 30 and until ! pgrep"',
            'echo "never run sleep 60"',
            "python3 -c 'import time; time.sleep(0.05)'",
            "python3 - <<'PY'\nimport time\ntime.sleep(30)\n# sleep 60\nPY",
            "cat <<EOF\nsleep 30\nuntil ! pgrep foo; do sleep 5; done\nEOF",
            "cat <<\\EOF\nsleep 30\nEOF",
            "cat <<'END-DOC'\nsleep 30\nEND-DOC",
            "python3 ~/.gemini/config/plugins/milestone-flow/scripts/job_wait.py 1234 /tmp/job.log",
        ]
        for cmd in allowed:
            reason = cg.detect_sleep_poll(cmd)
            self.assertIsNone(reason, f"unexpected block for: {cmd} -> {reason}")


class SquashMergeGuardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.repo = self.base / "proj"
        make_mf_repo(self.repo)

    def tearDown(self):
        self.tmp.cleanup()

    def event(self, cmd: str, cwd: Path | None = None) -> dict:
        return {
            "hookEventName": "PreToolUse",
            "cwd": str(cwd or self.repo),
            "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
        }

    def run_guard(self, cmd: str, *, cwd: Path | None = None, env: dict | None = None):
        merged = {
            "MILESTONE_FLOW_COMMAND_GUARD": "",
            "MILESTONE_FLOW_ALLOW_UNVERIFIED_MERGE": "",
            "MILESTONE_FLOW_ALLOW_SLEEP": "",
            **(env or {}),
        }
        return cg.on_pre_tool_use(self.event(cmd, cwd=cwd), self.repo, env=merged)

    def test_blocks_unverified_squash_merge_and_allows_after_suites_pass(self):
        git(self.repo, "checkout", "-qb", "feat/m1")
        (self.repo / "app.py").write_text("X = 2\n", encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "feat: update X")

        # No suites.py record yet -> denied (both chained and from main).
        deny1 = self.run_guard("git checkout main && git merge --squash feat/m1 && git commit -m 'feat: m1'")
        self.assertIsNotNone(deny1)
        self.assertEqual(deny1["decision"], "deny")
        self.assertIn("suites.py", deny1["reason"])

        # Run suites.py on feat/m1.
        self.assertEqual(suites.main_in(self.repo, [sys.executable, "-c", "pass"]), 0)
        # Finish doc commit on feat/m1 keeps suites pass valid.
        (self.repo / "ROADMAP.md").write_text("# Demo\n\nDone.\n", encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "docs: finish M1")

        # Chained checkout + merge from feat/m1 -> allowed.
        self.assertIsNone(
            self.run_guard("git checkout main && git merge --squash feat/m1 && git commit -m 'feat: m1'")
        )

        # Separate checkout main, then merge --squash feat/m1 -> ALSO allowed!
        git(self.repo, "checkout", "-q", "main")
        self.assertIsNone(self.run_guard("git merge --squash feat/m1"))

        # Subsequent code edit on feat/m1 without re-running suites.py -> denied again!
        git(self.repo, "checkout", "-q", "feat/m1")
        (self.repo / "app.py").write_text("X = 3\n", encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "feat: more code")
        git(self.repo, "checkout", "-q", "main")
        deny2 = self.run_guard("git merge --squash feat/m1")
        self.assertIsNotNone(deny2)
        self.assertEqual(deny2["decision"], "deny")
        self.assertIn("code changes since", deny2["reason"])

    def test_blocks_when_working_tree_has_dirty_code(self):
        git(self.repo, "checkout", "-qb", "feat/m1")
        (self.repo / "app.py").write_text("X = 2\n", encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "feat: x")
        self.assertEqual(suites.main_in(self.repo, [sys.executable, "-c", "pass"]), 0)
        # Dirty untracked python file blocks merge even with prior pass.
        (self.repo / "stray.py").write_text("Y = 1\n", encoding="utf-8")
        deny = self.run_guard("git checkout main && git merge --squash feat/m1")
        self.assertIsNotNone(deny)
        self.assertEqual(deny["decision"], "deny")
        self.assertIn("uncommitted code", deny["reason"])

    def test_pure_docs_bypass_allows_prose_but_not_skill_or_agent_prompts(self):
        # Pure docs branch (README.md + ROADMAP.md only) -> bypassed cleanly without suites.py.
        git(self.repo, "checkout", "-qb", "feat/docs-only")
        (self.repo / "README.md").write_text("# Demo\n\nQuickstart.\n", encoding="utf-8")
        (self.repo / "ROADMAP.md").write_text("# Demo\n\nUpdated.\n", encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "docs: quickstart")
        self.assertIsNone(self.run_guard("git checkout main && git merge --squash feat/docs-only"))
        git(self.repo, "checkout", "-q", "main")
        self.assertIsNone(self.run_guard("git merge --squash feat/docs-only"))

        # Branch changing SKILL.md -> NOT pure docs, must pass suites.py!
        git(self.repo, "checkout", "-qb", "feat/skill-edit")
        skill_path = self.repo / "plugins" / "demo" / "skills" / "x" / "SKILL.md"
        skill_path.parent.mkdir(parents=True)
        skill_path.write_text("# Skill\n", encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "feat: edit skill")
        git(self.repo, "checkout", "-q", "main")
        deny_skill = self.run_guard("git merge --squash feat/skill-edit")
        self.assertIsNotNone(deny_skill)
        self.assertEqual(deny_skill["decision"], "deny")

        # Branch changing agents/reviewer.md -> NOT pure docs, must pass suites.py!
        git(self.repo, "checkout", "-qb", "feat/agent-edit")
        agent_path = self.repo / "plugins" / "demo" / "agents" / "reviewer.md"
        agent_path.parent.mkdir(parents=True)
        agent_path.write_text("# Agent\n", encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "feat: edit agent")
        git(self.repo, "checkout", "-q", "main")
        deny_agent = self.run_guard("git merge --squash feat/agent-edit")
        self.assertIsNotNone(deny_agent)
        self.assertEqual(deny_agent["decision"], "deny")

    def test_executable_docs_cannot_bypass_after_prior_suites_record(self):
        # Record a prior suites.py pass on M1 and merge it to main.
        git(self.repo, "checkout", "-qb", "feat/m1")
        (self.repo / "app.py").write_text("X = 2\n", encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "feat: m1")
        self.assertEqual(suites.main_in(self.repo, [sys.executable, "-c", "pass"]), 0)
        git(self.repo, "checkout", "-q", "main")
        git(self.repo, "merge", "--squash", "feat/m1")
        git(self.repo, "commit", "-qm", "feat: merge m1")

        # Now M2 modifies ONLY SKILL.md and rules/AGENTS.md without re-running suites.py -> MUST DENY!
        git(self.repo, "checkout", "-qb", "feat/skill-m2")
        sk = self.repo / "plugins" / "demo" / "skills" / "x" / "SKILL.md"
        sk.parent.mkdir(parents=True)
        sk.write_text("# Skill v1\n", encoding="utf-8")
        rl = self.repo / "plugins" / "demo" / "rules" / "AGENTS.md"
        rl.parent.mkdir(parents=True)
        rl.write_text("# Rule v1\n", encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "feat: skill and rules")
        git(self.repo, "checkout", "-q", "main")
        deny = self.run_guard("git merge --squash feat/skill-m2")
        self.assertIsNotNone(deny)
        self.assertEqual(deny["decision"], "deny")

        # After running suites.py on feat/skill-m2, merge is allowed unless dirty SKILL.md exists.
        git(self.repo, "checkout", "-q", "feat/skill-m2")
        self.assertEqual(suites.main_in(self.repo, [sys.executable, "-c", "pass"]), 0)
        self.assertIsNone(self.run_guard("git checkout main && git merge --squash feat/skill-m2"))
        sk.write_text("# Skill dirty\n", encoding="utf-8")
        deny_dirty = self.run_guard("git checkout main && git merge --squash feat/skill-m2")
        self.assertIsNotNone(deny_dirty)
        self.assertEqual(deny_dirty["decision"], "deny")

    def test_redirections_herestrings_and_subshell_cd_do_not_break_or_bypass_merge_guard(self):
        git(self.repo, "checkout", "-qb", "feat/m1")
        (self.repo / "app.py").write_text("X = 2\n", encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "feat: m1")
        git(self.repo, "checkout", "-q", "main")

        # Here-strings, quoted `<<` (single or multi-line), hyphenated heredocs, arithmetic shift,
        # and subshell `(cd /tmp && ...)` must NOT bypass merge guard.
        for cmd in (
            "cat <<< word\ngit merge --squash feat/m1",
            'echo "a << b"\ngit merge --squash feat/m1',
            'git commit -m "fix parser\nhandles << EOF properly"\ngit merge --squash feat/m1',
            "cat << END-DOC\nhello\nEND-DOC\ngit merge --squash feat/m1",
            "echo $((1 << n))\ngit merge --squash feat/m1",
            "(cd /tmp && ls) && git merge --squash feat/m1",
        ):
            deny = self.run_guard(cmd)
            self.assertIsNotNone(deny, f"expected deny for {cmd}")
            self.assertEqual(deny["decision"], "deny")

        # Redirections (`>`, `>&/tmp/log`, `2>& 1`) on verified merge must NOT corrupt branch arg.
        git(self.repo, "checkout", "-q", "feat/m1")
        self.assertEqual(suites.main_in(self.repo, [sys.executable, "-c", "pass"]), 0)
        git(self.repo, "checkout", "-q", "main")
        for ok_cmd in (
            "git merge --squash >/tmp/m.log feat/m1",
            "git merge --squash >&/tmp/m.log feat/m1",
            "git merge --squash 2>& 1 feat/m1",
        ):
            self.assertIsNone(self.run_guard(ok_cmd), f"unexpected deny for {ok_cmd}")

    def test_linked_worktree_checks_worktree_state_not_main_checkout(self):
        (self.repo / ".gitignore").write_text(".agents/\n", encoding="utf-8")
        git(self.repo, "add", ".gitignore")
        git(self.repo, "commit", "-qm", "chore: ignore .agents")

        git(self.repo, "checkout", "-qb", "feat/wt-m2")
        (self.repo / "app.py").write_text("X = 9\n", encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "feat: wt change")
        self.assertEqual(suites.main_in(self.repo, [sys.executable, "-c", "pass"]), 0)
        git(self.repo, "checkout", "-q", "main")

        wt = self.repo / ".agents" / "worktrees" / "m2"
        git(self.repo, "worktree", "add", "-q", "-b", "wt-base", str(wt), "main")

        # Dirty code inside linked worktree (while main is clean) -> MUST DENY!
        (wt / "dirty_in_wt.py").write_text("Z = 1\n", encoding="utf-8")
        deny_wt = self.run_guard("git merge --squash feat/wt-m2", cwd=wt)
        self.assertIsNotNone(deny_wt)
        self.assertEqual(deny_wt["decision"], "deny")
        self.assertIn("dirty_in_wt.py", deny_wt["reason"])
        (wt / "dirty_in_wt.py").unlink()

        # Clean verified linked worktree while main has unrelated dirty code -> MUST ALLOW!
        (self.repo / "dirty_in_main.py").write_text("M = 1\n", encoding="utf-8")
        self.assertEqual(suites.main_in(wt, [sys.executable, "-c", "pass"]), 0)
        # Re-record feat/wt-m2 on wt's gitdir so passed_for(wt, feat/wt-m2) holds cleanly.
        wt_gd = suites.git_dir(wt)
        (wt_gd / suites.RECORD).write_text(git(self.repo, "rev-parse", "feat/wt-m2") + "\n", encoding="utf-8")
        self.assertIsNone(self.run_guard("git merge --squash feat/wt-m2", cwd=wt))

    def test_ignores_non_milestone_flow_repos_and_text_mentions(self):
        plain = self.base / "plain-repo"
        plain.mkdir()
        git(plain, "init", "-q", "-b", "main")
        (plain / "a.py").write_text("A = 1\n", encoding="utf-8")
        git(plain, "add", "-A")
        git(plain, "commit", "-qm", "init")
        git(plain, "checkout", "-qb", "feat/a")
        (plain / "a.py").write_text("A = 2\n", encoding="utf-8")
        git(plain, "add", "-A")
        git(plain, "commit", "-qm", "feat")
        git(plain, "checkout", "-q", "main")

        # Targeted via -C or cd from inside a milestone-flow repo -> allowed!
        self.assertIsNone(self.run_guard(f"git -C {plain} merge --squash feat/a"))
        self.assertIsNone(self.run_guard(f"cd {plain} && git merge --squash feat/a"))
        # Plain text mentions in commit messages / rg / heredocs -> allowed!
        self.assertIsNone(self.run_guard('git commit -m "guard git merge --squash"'))
        self.assertIsNone(self.run_guard('rg "git merge --squash" plugins/'))
        self.assertIsNone(self.run_guard("cat <<'EOF'\ngit merge --squash feat/x\nEOF"))

    def test_escape_hatches_and_cli_contract(self):
        git(self.repo, "checkout", "-qb", "feat/m1")
        (self.repo / "app.py").write_text("X = 2\n", encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "feat")
        git(self.repo, "checkout", "-q", "main")

        self.assertIsNone(
            self.run_guard("git merge --squash feat/m1", env={"MILESTONE_FLOW_ALLOW_UNVERIFIED_MERGE": "1"})
        )
        self.assertIsNone(
            self.run_guard("sleep 30", env={"MILESTONE_FLOW_ALLOW_SLEEP": "1"})
        )
        self.assertIsNone(
            self.run_guard("sleep 30 && git merge --squash feat/m1", env={"MILESTONE_FLOW_COMMAND_GUARD": "off"})
        )

        # CLI stdin/stdout contract
        env = {
            **os.environ,
            "MILESTONE_FLOW_COMMAND_GUARD": "",
            "MILESTONE_FLOW_ALLOW_UNVERIFIED_MERGE": "",
            "MILESTONE_FLOW_ALLOW_SLEEP": "",
        }
        p_deny = subprocess.run(
            [sys.executable, str(SCRIPT)],
            input=json.dumps(self.event("sleep 15")),
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        res = json.loads(p_deny.stdout)
        self.assertEqual(res["decision"], "deny")
        self.assertIn("job_wait.py", res["reason"])

        p_ok = subprocess.run(
            [sys.executable, str(SCRIPT)],
            input=json.dumps(self.event("git status")),
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(p_ok.stdout, "")


if __name__ == "__main__":
    unittest.main()
