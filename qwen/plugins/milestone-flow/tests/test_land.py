import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "land.py"
sys.path.insert(0, str(SCRIPT.parent))

import land  # noqa: E402

ID = ["-c", "user.name=t", "-c", "user.email=t@t"]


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
        self.env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_JOB_DIR", "QWEN_HOME")}
        self.holder = None
        self.home = Path(self.tmp.name) / "home"  # no sessions, so no test sees the real ones
        (self.home / ".qwen" / "projects").mkdir(parents=True)
        self.env["QWEN_HOME"] = str(self.home)

    def tearDown(self):
        if self.holder and land.alive(self.holder):
            os.kill(self.holder, 9)
        self.tmp.cleanup()

    def worktree(self, name, text="one\ntwo\n", trailers=("Ready-to-land: M1",)):
        """A worktree on feat/<name> whose one commit changes notes.txt."""
        return self.add_file_worktree(name, "notes.txt", text, trailers)

    def add_file_worktree(self, name, file, text, trailers=("Ready-to-land: M1",)):
        path = self.root / ".qwen" / "worktrees" / name
        git(self.root, "worktree", "add", "-q", "-b", f"feat/{name}", str(path), "main")
        (path / file).parent.mkdir(parents=True, exist_ok=True)
        (path / file).write_text(text)
        git(path, "add", file)
        git(path, "commit", "-qm", "feat: work", *[a for t in trailers for a in ("--trailer", t)])
        return path

    def run_land(self, *args, cwd=None, env=None):
        return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=cwd or self.root,
                              capture_output=True, text=True, env=env or self.env)

    def fake_session(self, cwd=""):
        """A live session: an orphan sleep process named by a runtime.json sidecar,
        the way 0.x names its sessions (no CLI to ask)."""
        self.holder = int(subprocess.run(["sh", "-c", "sleep 60 >/dev/null 2>&1 & echo $!"],
                                         capture_output=True, text=True).stdout)
        chats = self.home / ".qwen" / "projects" / "-proj" / "chats"
        chats.mkdir(parents=True, exist_ok=True)
        (chats / "s1.runtime.json").write_text(json.dumps(
            {"schema_version": 1, "pid": self.holder, "session_id": "s1",
             "work_dir": cwd or str(self.root), "hostname": socket.gethostname(),
             "started_at": 1.0, "qwen_version": "0.27.4"}))
        return self.holder

    def lock(self, path, pid):
        git(self.root, "worktree", "lock", "--reason", f"qwen session m1 (pid {pid} start 1)", str(path))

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
        git(self.root / ".qwen" / "worktrees" / "b", "commit", "-q", "--allow-empty", "-m",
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

    def test_a_live_lock_holder_keeps_its_worktree_and_nothing_lands(self):
        path = self.worktree("a")
        self.fake_session()
        self.lock(path, self.holder)
        r = self.run_land()
        self.assertEqual(r.returncode, 1)
        self.assertIn("still alive", r.stdout)
        self.assertNotIn("two", git(self.root, "show", "main:notes.txt"))

    def test_a_live_holder_is_never_landed_over_even_when_its_turn_ended(self):
        # 0.x can't query or stop another session: alive means wait for the user to close it
        path = self.worktree("a")
        self.fake_session()
        self.lock(path, self.holder)
        r = self.run_land()
        self.assertEqual(r.returncode, 1)
        self.assertIn("close it first", r.stdout)
        self.assertTrue(path.exists())

    def test_once_the_holder_is_gone_the_branch_lands(self):
        path = self.worktree("a")
        self.fake_session()
        self.lock(path, self.holder)
        os.kill(self.holder, 9)
        for _ in range(100):  # init reaps the orphan; a zombie still answers kill(pid, 0)
            if not land.alive(self.holder):
                break
            time.sleep(0.05)
        self.holder = None
        r = self.run_land()
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertFalse(path.exists())

    def test_an_unlocked_worktree_whose_session_is_alive_stays(self):
        path = self.worktree("a")
        self.fake_session(cwd=str(path))
        r = self.run_land()
        self.assertEqual(r.returncode, 1)
        self.assertIn("still alive", r.stdout)
        self.assertTrue(path.exists())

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

    def test_an_unlocked_worktree_with_no_live_session_lands(self):
        path = self.worktree("a")
        self.assertEqual(self.run_land().returncode, 0)
        self.assertFalse(path.exists())

    def test_a_live_lock_holder_the_sidecars_dont_list_still_stops_the_landing(self):
        path = self.worktree("a")
        self.fake_session()
        self.lock(path, self.holder)
        (self.home / ".qwen" / "projects" / "-proj" / "chats" / "s1.runtime.json").unlink()
        r = self.run_land()
        self.assertEqual(r.returncode, 1)
        self.assertIn("still alive", r.stdout)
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
