import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1] / "skills" / "tour"
sys.path.insert(0, str(SKILL))

import open_stop  # noqa: E402


class Fake(unittest.TestCase):
    """A fake home with lock files, a runtime folder with nvim's sockets, a project."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.home = root / "home"
        self.runtime = root / "run"
        self.project = root / "proj dir"
        for folder in (self.home / ".claude-personal" / "ide", self.runtime, self.project):
            folder.mkdir(parents=True)
        self.file = self.project / "calc.py"
        self.file.write_text("def add(a, b):\n    return a + b\n\n\ndef total(xs):\n    return sum(xs)\n")
        self.env = {"XDG_RUNTIME_DIR": str(self.runtime)}

    def tearDown(self):
        self.tmp.cleanup()

    def nvim(self, port, folder, pid=None, name="Neovim", socket=True):
        """A lock file, and the socket of the nvim it names (pid: this process by default)."""
        pid = pid or os.getpid()
        (self.home / ".claude-personal" / "ide" / f"{port}.lock").write_text(
            json.dumps({"pid": pid, "ideName": name, "workspaceFolders": [str(folder)]})
        )
        address = self.runtime / f"nvim.{pid}.0"
        if socket:
            address.touch()
        return str(address)

    def find(self, env=None):
        return open_stop.find_nvim(self.file, {**self.env, **(env or {})}, self.home)


class FindTest(Fake):
    def test_the_nvim_claude_runs_inside_comes_first(self):
        self.assertEqual(self.find({"NVIM": "/tmp/mine"}), (["/tmp/mine"], ""))

    def test_the_nvim_that_started_this_claude(self):
        mine = self.nvim(111, "/elsewhere")
        self.assertEqual(self.find({"CLAUDE_CODE_SSE_PORT": "111"}), ([mine], ""))

    def test_the_only_nvim_with_the_project_open(self):
        mine = self.nvim(111, self.project)
        self.nvim(222, "/elsewhere", pid=os.getppid())
        self.assertEqual(self.find(), ([mine], ""))

    def test_a_folder_below_the_projects_does_not_count_but_one_above_does(self):
        below = self.project / "sub"
        below.mkdir()
        self.nvim(111, below)
        self.assertEqual(self.find()[0], [])
        mine = self.nvim(111, self.project.parent)
        self.assertEqual(self.find()[0], [mine])

    def test_two_nvims_in_the_project_are_not_guessed(self):
        self.nvim(111, self.project)
        self.nvim(222, self.project, pid=os.getppid())
        addresses, why = self.find()
        self.assertEqual(addresses, [])
        self.assertIn("2 nvims", why)

    def test_the_port_picks_one_of_two(self):
        self.nvim(111, self.project)
        second = self.nvim(222, self.project, pid=os.getppid())
        self.assertEqual(self.find({"CLAUDE_CODE_SSE_PORT": "222"}), ([second], ""))

    def test_no_nvim_has_the_project_open(self):
        self.nvim(111, "/elsewhere")
        self.assertEqual(self.find(), ([], "no nvim has this project open"))

    def test_a_nvim_that_is_gone_does_not_count(self):
        dead = subprocess.Popen(["true"])
        dead.wait()
        self.nvim(111, self.project, pid=dead.pid)
        self.assertEqual(self.find()[0], [])
        self.nvim(112, self.project, socket=False)
        self.assertEqual(self.find()[0], [])

    def test_locks_of_other_editors_and_garbage_are_ignored(self):
        self.nvim(111, self.project, name="Visual Studio Code")
        (self.home / ".claude-personal" / "ide" / "222.lock").write_text("{not json")
        (self.home / ".claude-personal" / "ide" / "333.lock").write_text('{"pid": "x"}')
        self.assertEqual(self.find()[0], [])

    def test_locks_of_every_account_are_read(self):
        (self.home / ".claude" / "ide").mkdir(parents=True)
        mine = self.nvim(111, self.project)
        os.rename(self.home / ".claude-personal" / "ide" / "111.lock", self.home / ".claude" / "ide" / "111.lock")
        self.assertEqual(self.find()[0], [mine])


class MainTest(Fake):
    def run_main(self, *argv, env=None):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = open_stop.main(list(argv), {**self.env, **(env or {})}, self.home)
        return code, out.getvalue(), err.getvalue()

    def test_without_an_nvim_it_prints_the_line_to_type(self):
        code, out, _ = self.run_main(str(self.file), "6")
        escaped = str(self.file).replace(" ", "\\ ")
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines()[0], f":e +6 {escaped}")
        self.assertIn("no nvim has this project open", out.splitlines()[1])

    def test_a_nvim_that_does_not_answer_falls_back_to_the_line(self):
        _, out, _ = self.run_main(str(self.file), "6", env={"NVIM": str(self.runtime / "nobody")})
        self.assertTrue(out.startswith(":e +6 "))
        self.assertIn("did not answer", out)

    def test_a_file_that_is_not_there_is_an_error(self):
        code, out, err = self.run_main(str(self.project / "nope.py"), "1")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("is not a file", err)

    def test_a_line_that_is_not_a_number(self):
        self.assertEqual(self.run_main(str(self.file), "x")[0], 2)
        self.assertEqual(self.run_main(str(self.file), "0")[0], 2)
        self.assertEqual(self.run_main(str(self.file), "\u00b2")[0], 2)  # a digit that int() refuses
        self.assertEqual(self.run_main(str(self.file), "\u0661\u0660")[0], 2)  # Arabic-Indic 10
        self.assertEqual(self.run_main(str(self.file))[0], 2)

    def test_quotes_in_a_name_reach_vimscript_intact(self):
        self.assertEqual(open_stop.vim_string("it's"), "'it''s'")


@unittest.skipUnless(shutil.which("nvim"), "nvim is not installed")
class NvimTest(Fake):
    """The Lua side, in a real nvim started headless on a socket."""

    def setUp(self):
        super().setUp()
        self.socket = str(Path(self.tmp.name) / "nvim.sock")
        self.proc = None

    def tearDown(self):
        if self.proc:
            self.proc.kill()
            self.proc.wait()
        super().tearDown()

    def start(self, *commands):
        args = ["nvim", "--headless", "--clean", "--listen", self.socket]
        for command in commands:
            args += ["-c", command]
        self.proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            if os.path.exists(self.socket):
                return
            time.sleep(0.05)
        self.fail("nvim did not start")

    def ask(self, expr):
        done = subprocess.run(
            ["nvim", "--server", self.socket, "--remote-expr", expr],
            capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout

    def stop(self, line, symbol="", file=None):
        code, out, _ = MainTest.run_main(self, str(file or self.file), str(line), *([symbol] if symbol else []), env={"NVIM": self.socket})
        self.assertEqual(code, 0)
        return out.strip()

    def where(self):
        return self.ask("luaeval('vim.fn.fnamemodify(vim.api.nvim_buf_get_name(0), \":t\") .. \":\" .. vim.fn.line(\".\") .. \":\" .. vim.fn.col(\".\")')")

    def test_the_stop_opens_with_the_cursor_on_the_symbol(self):
        self.start()
        self.assertEqual(self.stop(5, "total"), "opened")
        self.assertEqual(self.where(), "calc.py:5:5")

    def test_without_a_symbol_the_cursor_is_on_the_first_word(self):
        self.start()
        self.stop(2)
        self.assertEqual(self.where(), "calc.py:2:5")

    def test_a_symbol_that_is_not_on_the_line_is_said(self):
        self.start()
        self.assertEqual(self.stop(2, "total"), 'opened, but "total" is not on line 2')

    def test_a_line_past_the_end_is_said(self):
        self.start()
        self.assertEqual(self.stop(99), "opened, but the file has only 6 lines")
        self.assertEqual(self.where().split(":")[1], "6")

    def test_a_terminal_window_is_left_alone(self):
        self.start("terminal sleep 60")
        self.assertEqual(self.ask("luaeval('vim.bo.buftype')"), "terminal")
        self.assertEqual(self.stop(1), "opened")
        self.assertEqual(self.ask("luaeval('#vim.api.nvim_list_wins()')"), "2")
        self.assertEqual(self.where(), "calc.py:1:1")
        self.assertEqual(self.ask("luaeval('#vim.fn.win_findbuf(vim.fn.bufnr(\"term://\"))')"), "1")

    def test_unsaved_work_in_the_window_is_kept(self):
        other = self.project / "other.py"
        other.write_text("x = 1\n")
        self.start("set nohidden", f"edit {other}", "normal! Aedited")
        self.stop(1, file=self.file)
        self.assertEqual(self.where(), "calc.py:1:1")
        self.assertEqual(self.ask(f"getbufvar(bufnr('{other}'), '&modified')"), "1")

    def test_a_window_that_shows_the_file_is_the_one_used(self):
        other = self.project / "other.py"
        other.write_text("x = 1\n")
        self.start(f"edit {self.file}", f"rightbelow vsplit {other}")
        self.assertEqual(self.where(), "other.py:1:1")
        self.stop(5, "total")
        self.assertEqual(self.where(), "calc.py:5:5")
        self.assertEqual(self.ask("luaeval('#vim.api.nvim_list_wins()')"), "2")
        self.assertEqual(self.ask("luaeval('vim.fn.fnamemodify(vim.fn.bufname(vim.fn.winbufnr(2)), \":t\")')"), "other.py")

    def test_a_second_stop_in_the_same_file_reuses_its_window(self):
        self.start()
        self.stop(1)
        self.stop(5, "total")
        self.assertEqual(self.ask("luaeval('#vim.api.nvim_list_wins()')"), "1")
        self.assertEqual(self.where(), "calc.py:5:5")

    def test_through_the_port_of_the_lock_file(self):
        self.start()
        link = self.runtime / f"nvim.{self.proc.pid}.0"
        link.symlink_to(self.socket)
        self.nvim(111, self.project, pid=self.proc.pid)
        code, out, _ = MainTest.run_main(self, str(self.file), "5", "total", env={"CLAUDE_CODE_SSE_PORT": "111"})
        self.assertEqual((code, out.strip()), (0, "opened"))
        self.assertEqual(self.where(), "calc.py:5:5")


if __name__ == "__main__":
    unittest.main()
