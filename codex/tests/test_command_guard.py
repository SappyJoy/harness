import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUARD_PATH = ROOT / "plugins/milestone-flow/hooks/command_guard.py"
SUITES_PATH = ROOT / "plugins/milestone-flow/scripts/suites.py"

SPEC_G = importlib.util.spec_from_file_location("command_guard", GUARD_PATH)
GUARD = importlib.util.module_from_spec(SPEC_G)
sys.modules["command_guard"] = GUARD
SPEC_G.loader.exec_module(GUARD)

SPEC_S = importlib.util.spec_from_file_location("suites", SUITES_PATH)
SUITES = importlib.util.module_from_spec(SPEC_S)
sys.modules["suites"] = SUITES
SPEC_S.loader.exec_module(SUITES)


def _git(repo: Path, *args: str) -> str:
    res = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True)
    return res.stdout.strip()


def _make_milestone_repo(base: Path) -> Path:
    repo = base / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    (repo / ".agent/milestones").mkdir(parents=True)
    (repo / "ROADMAP.md").write_text("# Demo\n", encoding="utf-8")
    (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "chore: init")
    return repo


def _bash_event(cwd: Path, command: str) -> dict:
    return {
        "hook_event_name": "PreToolUse",
        "cwd": str(cwd),
        "tool_name": "Bash",
        "tool_input": {"command": command},
    }


class CommandGuardSleepTests(unittest.TestCase):
    def test_blocks_raw_sleep_and_polling_loops(self):
        blocked = [
            "sleep 5",
            "sleep 1",
            "sleep 10 && echo done",
            "while true; do sleep 2; tail -n 5 out.log; done",
            "until ! pgrep -f worker; do sleep 1; done",
            "until ! pidof worker; do echo wait; done",
            "while kill -0 12345; do echo wait; done",
            "for i in 1 2 3; do sleep 2; done",
            "sleep 2 && tail -n 10 build.log",
            "bash -c 'sleep 8 && echo hi'",
            "sh -c 'sleep 2'",
            "bash -c -- 'sleep 2'",
            "bash -c - 'sleep 10'",
            "bash -O extglob -c 'sleep 10'",
            "sh -c -e 'sleep 2 && git -C /tmp status'",
            "bash <<< 'sleep 10'",
            "bash <<'EOF'\nsleep 10\nEOF",
            "<<'EOF' bash\nsleep 10\nEOF",
            'FOO="a b" bash <<\'EOF\'\nsleep 10\nEOF',
            "bash <<'EOF'\nsleep 10",
            'echo "$(sleep 10)"',
            'echo `sleep 10`',
            'echo `echo "a\\""; sleep 10`',
            "bash -c $'echo ok\\nsleep 10'",
            'echo "$((sleep 10); echo ok)"',
            'echo $(( $(sleep 10; echo 1) + 1 ))',
            '((\n  x = 1 << 2\n))\nsleep 30',
            'while true; do x="$(sleep 1; echo ok)"; done',
            'while true; do x="$(pgrep myjob)"; done',
            "while true; do\nbash <<'EOF'\nsleep 1\necho ok\nEOF\ndone",
            "while kill -s 0 12345; do echo wait; done",
            "env -C /tmp sleep 10",
            "timeout --signal KILL 30 sleep 10",
            "nice -n10 sleep 10",
            "printf $'don\\'t\\n'; sleep 10",
            'msg="$(\n  # don\'t fail\n  echo ok\n)" && sleep 30',
        ]
        for cmd in blocked:
            res = GUARD.on_pre_tool_use(_bash_event(Path.cwd(), cmd), env={})
            self.assertIsNotNone(res, f"expected deny for: {cmd}")
            out = res["hookSpecificOutput"]
            self.assertEqual(out["hookEventName"], "PreToolUse")
            self.assertEqual(out["permissionDecision"], "deny")
            self.assertIn("job_wait.py", out["permissionDecisionReason"])

        # Comment with apostrophe inside "$(...)", command substitutions, wrapper flags,
        # ANSI-C quotes, and shell heredocs must not hide squash-merge.
        for merge_cmd in (
            'msg="$(\n  # don\'t merge\n  echo ok\n)" && git merge --squash feat/x',
            'x="$(git merge --squash feat/x)"',
            'git -C $(git rev-parse --show-toplevel) merge --squash feat/x',
            'bash <<\'EOF\'\ngit merge --squash feat/x\nEOF',
            'bash <<< "git merge --squash feat/x"',
            'echo ${x:-<<EOF}\ngit merge --squash feat/x',
            'cat <<"\\EOF"\n\\EOF\ngit merge --squash feat/x',
            'cat <<EOF#1\nhi\nEOF#1\ngit merge --squash feat/x',
            "echo $'don\\'t <<EOF'\ngit merge --squash feat/x",
            '(true)#<<EOF\ngit merge --squash feat/x',
        ):
            self.assertEqual(
                len(GUARD.find_squash_merges(merge_cmd, Path.cwd())),
                1,
                f"missed squash merge in: {merge_cmd!r}",
            )

    def test_allows_legitimate_short_startup_delay_and_heredocs(self):
        allowed = [
            "echo 'sleep 60'",
            "bash scripts/run.sh -c 'sleep 60'",
            "bash scripts/run.sh <<< 'sleep 10'",
            "bash -c 'cat' <<< 'sleep 10'",
            "bash scripts/run.sh <<'EOF'\nsleep 10\nEOF",
            'echo `echo "a\\" && sleep 10"`',
            "((echo a) && echo b)\ncat <<'EOF'\nsleep 30\nEOF\n",
            'cat <<""\nsleep 30\n\n',
            "python3 - <<'EOF'\nimport time\n# sleep 30\nwhile true; do sleep 5; done\nEOF\n",
            'git commit -m "$(cat <<\'EOF\'\nfeat: block "foo && sleep 10" in guard\nEOF\n)"',
            'git commit -m "$(cat <<\'EOF\'\nfeat: explain "git checkout main && git merge --squash feat/foo"\nEOF\n)"',
            'n="$((1 + 2))"\ncat <<\'EOF\'\nsleep 30\nEOF\n',
            'echo "$(echo "$((1 + 2))")"\ncat <<\'EOF\'\nsleep 30\nEOF\n',
            'echo "$(x=$((1 + (2 * 3))); cat <<\'EOF\'\nfeat: foo)" && sleep 30\nEOF\n)"',
            'msg="$(\n  # step 1) do work\n  echo "a && sleep 30"\n)"',
            "server & sleep 1 && curl -sf http://127.0.0.1:8080/health",
            "for i in 1 2; do sleep 0.5; curl -sf http://127.0.0.1:8080/; done",
            "git status",
        ]
        for cmd in allowed:
            self.assertIsNone(GUARD.on_pre_tool_use(_bash_event(Path.cwd(), cmd), env={}), f"unexpected deny for: {cmd}")
            self.assertEqual(GUARD.find_squash_merges(cmd, Path.cwd()), [], f"bogus squash merge for: {cmd}")

    def test_sleep_escape_hatches(self):
        ev = _bash_event(Path.cwd(), "sleep 30")
        self.assertIsNone(GUARD.on_pre_tool_use(ev, env={"MILESTONE_FLOW_ALLOW_SLEEP": "1"}))
        self.assertIsNone(GUARD.on_pre_tool_use(ev, env={"MILESTONE_FLOW_COMMAND_GUARD": "off"}))


class CommandGuardSuitesAndMergeTests(unittest.TestCase):
    def test_is_doc_excludes_skills_agents_rules_and_book(self):
        self.assertTrue(SUITES.is_doc("README.md"))
        self.assertTrue(SUITES.is_doc("docs/port.md"))
        self.assertTrue(SUITES.is_doc(".agent/archive/M1.md"))
        self.assertTrue(SUITES.is_doc("notes/Topic.md"))
        self.assertFalse(SUITES.is_doc("plugins/milestone-flow/skills/milestone/SKILL.md"))
        self.assertFalse(SUITES.is_doc("config/agents/milestone-reviewer.toml"))
        self.assertFalse(SUITES.is_doc("plugins/x/agents/reviewer.md"))
        self.assertFalse(SUITES.is_doc("rules/AGENTS.md"))
        self.assertFalse(SUITES.is_doc("src/app.py"))

    def test_blocks_squash_merge_until_suites_pass_and_allows_doc_finish_commits(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = _make_milestone_repo(Path(folder))
            _git(repo, "checkout", "-b", "feat/demo")
            (repo / "app.py").write_text("x = 2\n", encoding="utf-8")
            _git(repo, "add", "app.py")
            _git(repo, "commit", "-m", "feat: update app")

            # No suites.py pass recorded yet -> blocked (including dynamic -C, subshell cd + cmdsub, and shell heredoc before cd)!
            merge_cmd = "git checkout main && git merge --squash feat/demo"
            for blocked_merge, ev_cwd in (
                (merge_cmd, repo),
                ("git -C $(git rev-parse --show-toplevel) merge --squash feat/demo", repo),
                (f'(cd "{repo}" && x="$(git merge --squash feat/demo)")', Path(folder)),
                (f'cd "{repo}"\nbash <<\'EOF\'\ngit merge --squash feat/demo\nEOF\ncd /tmp', Path(folder)),
            ):
                res = GUARD.on_pre_tool_use(_bash_event(ev_cwd, blocked_merge), env={})
                self.assertIsNotNone(res, f"expected deny for: {blocked_merge}")
                self.assertIn("suites.py", res["hookSpecificOutput"]["permissionDecisionReason"])

            # Dirty uncommitted code blocks suites.py recording!
            (repo / "app.py").write_text("x = 3\n", encoding="utf-8")
            self.assertEqual(SUITES.main_in(repo, [sys.executable, "-c", "pass"]), 1)
            (repo / "app.py").write_text("x = 2\n", encoding="utf-8")

            # Clean suites.py run records HEAD as passed.
            self.assertEqual(SUITES.main_in(repo, [sys.executable, "-c", "pass"]), 0)
            self.assertTrue(SUITES.passed_for(repo, "feat/demo"))

            # Finish doc commit on branch keeps suites record valid!
            (repo / "ROADMAP.md").write_text("# Demo\n\nUpdated.\n", encoding="utf-8")
            _git(repo, "add", "ROADMAP.md")
            _git(repo, "commit", "-m", "docs: finish")
            self.assertTrue(SUITES.passed_for(repo, "feat/demo"))

            # Squash merge is now allowed!
            self.assertIsNone(GUARD.on_pre_tool_use(_bash_event(repo, merge_cmd), env={}))

            # Another code change invalidates suites record -> blocked again!
            (repo / "app.py").write_text("x = 4\n", encoding="utf-8")
            _git(repo, "add", "app.py")
            _git(repo, "commit", "-m", "fix: unverified change")
            res2 = GUARD.on_pre_tool_use(_bash_event(repo, merge_cmd), env={})
            self.assertIsNotNone(res2)
            self.assertIn("code changes since the last recorded", res2["hookSpecificOutput"]["permissionDecisionReason"])

            # Escape hatch allows override.
            self.assertIsNone(GUARD.on_pre_tool_use(_bash_event(repo, merge_cmd), env={"MILESTONE_FLOW_ALLOW_UNVERIFIED_MERGE": "1"}))

    def test_allows_pure_docs_branch_squash_merge_and_blocks_skill_md_without_suites(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = _make_milestone_repo(Path(folder))
            _git(repo, "checkout", "-b", "docs/readme")
            (repo / "README.md").write_text("# Readme\n", encoding="utf-8")
            _git(repo, "add", "README.md")
            _git(repo, "commit", "-m", "docs: add readme")
            self.assertIsNone(
                GUARD.on_pre_tool_use(_bash_event(repo, "git checkout main && git merge --squash docs/readme"), env={})
            )

            _git(repo, "checkout", "main")
            _git(repo, "checkout", "-b", "feat/skill")
            (repo / "skills/a").mkdir(parents=True)
            (repo / "skills/a/SKILL.md").write_text("# Skill\n", encoding="utf-8")
            _git(repo, "add", "skills/a/SKILL.md")
            _git(repo, "commit", "-m", "feat: skill")
            res = GUARD.on_pre_tool_use(_bash_event(repo, "git checkout main && git merge --squash feat/skill"), env={})
            self.assertIsNotNone(res)

    def test_linked_worktree_propagates_suites_record_to_common_git_dir(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            repo = _make_milestone_repo(base)
            wt = base / "wt"
            _git(repo, "worktree", "add", "-b", "feat/wt", str(wt), "HEAD")
            (wt / "app.py").write_text("x = 9\n", encoding="utf-8")
            _git(wt, "add", "app.py")
            _git(wt, "commit", "-m", "feat: wt change")
            self.assertEqual(SUITES.main_in(wt, [sys.executable, "-c", "pass"]), 0)
            self.assertTrue(SUITES.passed_for(repo, "feat/wt"))
            self.assertIsNone(GUARD.on_pre_tool_use(_bash_event(repo, "git merge --squash feat/wt"), env={}))


if __name__ == "__main__":
    unittest.main()
