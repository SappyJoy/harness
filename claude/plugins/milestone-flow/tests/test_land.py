import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "land.py"
sys.path.insert(0, str(SCRIPT.parent))

import land  # noqa: E402

ID = ["-c", "user.name=t", "-c", "user.email=t@t"]

FAKE_CLAUDE = """#!/bin/sh
# agents: one session holding the lock; stop: end the holder
case "$1" in
  agents) printf '[{"id": "s1", "name": "m1", "pid": %s, "state": "%s", "kind": "background", "cwd": "%s"}]' "$HOLDER" "$HOLDER_STATE" "$AGENT_CWD" ;;
  stop) echo "stop $2" >> "$STOPPED"; kill "$HOLDER" ;;
esac
"""


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *ID, *args], check=True,
                          capture_output=True, text=True).stdout.strip()


class LandTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "proj"
        self.root.mkdir()
        git(self.root, "init", "-q", "-b", "main")
        (self.root / ".agent" / "archive").mkdir(parents=True)
        (self.root / ".agent" / "archive" / ".keep").write_text("")
        (self.root / "notes.txt").write_text("one\n")
        git(self.root, "add", ".")
        git(self.root, "commit", "-qm", "init")
        self.env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_JOB_DIR", "CLAUDE_BIN")}
        self.holder = None
        none = Path(self.tmp.name) / "claude-none"  # no sessions, so no test asks the real `claude`
        none.write_text("#!/bin/sh\necho '[]'\n")
        none.chmod(0o755)
        self.env["CLAUDE_BIN"] = str(none)

    def tearDown(self):
        if self.holder and land.alive(self.holder):
            os.kill(self.holder, 9)
        self.tmp.cleanup()

    def worktree(self, name, text="one\ntwo\n", trailers=("Ready-to-land: M1",)):
        """A worktree on feat/<name> whose one commit changes notes.txt."""
        return self.add_file_worktree(name, "notes.txt", text, trailers)

    def add_file_worktree(self, name, file, text, trailers=("Ready-to-land: M1",)):
        path = self.root / ".claude" / "worktrees" / name
        git(self.root, "worktree", "add", "-q", "-b", f"feat/{name}", str(path), "main")
        (path / file).parent.mkdir(parents=True, exist_ok=True)
        (path / file).write_text(text)
        git(path, "add", file)
        git(path, "commit", "-qm", "feat: work", *[a for t in trailers for a in ("--trailer", t)])
        return path

    def run_land(self, *args, cwd=None, env=None):
        return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=cwd or self.root,
                              capture_output=True, text=True, env=env or self.env)

    def fake_claude(self, state, cwd=""):
        # an orphan, so that init reaps it once the fake `claude stop` kills it
        self.holder = int(subprocess.run(["sh", "-c", "sleep 60 >/dev/null 2>&1 & echo $!"],
                                         capture_output=True, text=True).stdout)
        fake = Path(self.tmp.name) / "claude"
        fake.write_text(FAKE_CLAUDE)
        fake.chmod(0o755)
        stopped = Path(self.tmp.name) / "stopped"
        self.env.update(CLAUDE_BIN=str(fake), HOLDER=str(self.holder),
                        HOLDER_STATE=state, STOPPED=str(stopped), AGENT_CWD=cwd)
        return stopped

    def lock(self, path, pid):
        git(self.root, "worktree", "lock", "--reason", f"claude session m1 (pid {pid} start 1)", str(path))

    def test_a_marked_branch_is_ready_and_an_unmarked_one_is_not(self):
        self.worktree("a")
        self.worktree("b", trailers=())
        rows = land.ready(self.root)
        self.assertEqual([(r["branch"], r["milestone"]) for r in rows], [("feat/a", "M1")])

    def test_a_mark_in_a_paragraph_before_the_trailers_counts_too(self):
        # a runner wrote `-m "Ready-to-land: M1" -m "Co-Authored-By: ..."` (M74's skill tests)
        path = self.worktree("a", trailers=())
        git(path, "commit", "-q", "--allow-empty", "-m", "docs: done", "-m", "Ready-to-land: M1",
            "-m", "Co-Authored-By: A <a@b.c>")
        self.worktree("b", trailers=())
        git(self.root / ".claude" / "worktrees" / "b", "commit", "-q", "--allow-empty", "-m",
            "docs: notes", "-m", "Not Ready-to-land: M1 yet.")
        rows = land.ready(self.root)
        self.assertEqual([(r["branch"], r["milestone"]) for r in rows], [("feat/a", "M1")])

    def test_landing_puts_the_work_on_main_and_removes_worktree_and_branch(self):
        path = self.worktree("a")
        r = self.run_land()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("two", git(self.root, "show", "main:notes.txt"))
        self.assertFalse(path.exists())
        self.assertEqual(git(self.root, "branch", "--list", "feat/a"), "")
        self.assertEqual(git(self.root, "status", "--porcelain"), "")

    def test_main_moved_since_the_branch_started_is_rebased_onto(self):
        path = self.add_file_worktree("a", "b.txt", "b\n")
        (self.root / "c.txt").write_text("c\n")
        git(self.root, "add", "c.txt")
        git(self.root, "commit", "-qm", "on main meanwhile")
        self.assertEqual(self.run_land().returncode, 0)
        self.assertEqual(git(self.root, "log", "--format=%s", "-2").splitlines(),
                         ["feat: work", "on main meanwhile"])
        self.assertFalse(path.exists())

    def test_a_conflict_names_the_files_and_changes_nothing(self):
        path = self.worktree("a", text="one\nbranch\n")
        (self.root / "notes.txt").write_text("one\nmain\n")
        git(self.root, "commit", "-qam", "main edit")
        before = git(self.root, "rev-parse", "main"), git(self.root, "rev-parse", "feat/a")
        r = self.run_land()
        self.assertEqual(r.returncode, 1)
        self.assertIn("conflict with main in notes.txt", r.stdout)
        self.assertEqual((git(self.root, "rev-parse", "main"), git(self.root, "rev-parse", "feat/a")), before)
        self.assertEqual(git(path, "status", "--porcelain"), "")

    def test_uncommitted_changes_in_the_worktree_stop_it(self):
        path = self.worktree("a")
        (path / "stray.txt").write_text("x")
        r = self.run_land()
        self.assertEqual(r.returncode, 1)
        self.assertIn("uncommitted changes", r.stdout)
        self.assertNotIn("two", git(self.root, "show", "main:notes.txt"))

    def test_a_session_still_working_keeps_its_worktree_and_nothing_lands(self):
        path = self.worktree("a")
        stopped = self.fake_claude("working")
        self.lock(path, self.holder)
        r = self.run_land()
        self.assertEqual(r.returncode, 1)
        self.assertIn("is working", r.stdout)
        self.assertNotIn("two", git(self.root, "show", "main:notes.txt"))
        self.assertFalse(stopped.exists())

    def test_a_finished_session_is_stopped_and_its_worktree_goes(self):
        path = self.worktree("a")
        stopped = self.fake_claude("done")
        self.lock(path, self.holder)
        r = self.run_land()
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(stopped.read_text(), "stop s1\n")
        self.assertFalse(path.exists())

    def test_a_session_blocked_after_its_hand_off_is_stopped_and_lands(self):
        # Claude Code 2.1.314 marks a session "blocked" when its last message leaves the
        # landing to someone else (M74's skill tests); its branch is handed off all the same
        path = self.worktree("a")
        stopped = self.fake_claude("blocked")
        self.lock(path, self.holder)
        r = self.run_land()
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(stopped.read_text(), "stop s1\n")
        self.assertFalse(path.exists())

    def test_an_unlocked_worktree_whose_session_is_blocked_lands_too(self):
        path = self.worktree("a")
        self.fake_claude("blocked", cwd=str(path))
        self.assertEqual(self.run_land().returncode, 0)
        self.assertFalse(path.exists())

    def test_a_stale_lock_is_removed_with_the_worktree(self):
        path = self.worktree("a")
        dead = subprocess.Popen(["true"])
        dead.wait()
        self.lock(path, dead.pid)
        self.assertEqual(self.run_land().returncode, 0)
        self.assertFalse(path.exists())

    def test_a_checkout_on_another_branch_still_moves_main(self):
        self.worktree("a")
        git(self.root, "switch", "-q", "-c", "feat/other")
        self.assertEqual(self.run_land().returncode, 0)
        self.assertIn("two", git(self.root, "show", "main:notes.txt"))
        self.assertEqual(git(self.root, "branch", "--show-current"), "feat/other")
        self.assertEqual(git(self.root, "branch", "--list", "feat/a"), "")

    def test_a_lock_without_a_reason_is_removed_with_the_worktree(self):
        path = self.worktree("a")
        git(self.root, "worktree", "lock", str(path))
        self.assertEqual(self.run_land().returncode, 0)
        self.assertFalse(path.exists())

    def test_an_unlocked_worktree_whose_background_session_still_works_stays(self):
        path = self.worktree("a")
        self.fake_claude("working", cwd=str(path))
        r = self.run_land()
        self.assertEqual(r.returncode, 1)
        self.assertIn("is working", r.stdout)
        self.assertTrue(path.exists())

    def test_without_a_claude_to_ask_an_unlocked_worktree_stays_too(self):
        path = self.worktree("a")
        self.env["CLAUDE_BIN"] = "/nonexistent/claude"
        r = self.run_land()
        self.assertEqual(r.returncode, 1)
        self.assertIn("unknown", r.stdout)
        self.assertTrue(path.exists())

    def test_without_a_claude_to_ask_a_live_lock_holder_stops_it_without_a_crash(self):
        path = self.worktree("a")
        self.fake_claude("done")
        self.lock(path, self.holder)
        self.env["CLAUDE_BIN"] = "/nonexistent/claude"
        r = self.run_land()
        self.assertEqual(r.returncode, 1)
        self.assertIn("unknown", r.stdout)
        self.assertTrue(path.exists())

    def test_a_named_worktree_lands_alone(self):
        a = self.add_file_worktree("a", "a.txt", "a\n")
        b = self.add_file_worktree("b", "b.txt", "b\n")
        self.assertEqual(self.run_land(str(a)).returncode, 0)
        self.assertFalse(a.exists())
        self.assertTrue(b.exists())

    def test_it_refuses_in_a_worktree_and_in_a_background_session(self):
        path = self.worktree("a")
        self.assertEqual(self.run_land(cwd=path).returncode, 2)
        r = self.run_land(env={**self.env, "CLAUDE_JOB_DIR": "/x"})
        self.assertEqual(r.returncode, 2)
        self.assertIn("hands off", r.stderr)
        self.assertTrue(path.exists())

    def test_json_lists_ready_rows_for_the_board(self):
        path = self.worktree("a", trailers=("Ready-to-land: M2",))
        rows = json.loads(self.run_land("--json").stdout)
        self.assertEqual([(r["milestone"], r["path"]) for r in rows], [("M2", str(path))])


if __name__ == "__main__":
    unittest.main()
