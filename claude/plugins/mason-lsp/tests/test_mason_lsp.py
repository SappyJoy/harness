import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / "libexec" / "mason"
HOOK = ROOT / "scripts" / "first_lookup.py"
sys.path.insert(0, str(HOOK.parent))

import first_lookup as fl  # noqa: E402


def fake_binary(directory: Path, name: str, output: str) -> None:
    path = directory / name
    path.write_text(f'#!/bin/sh\necho "{output} $*"\n')
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


class LauncherTest(unittest.TestCase):
    def run_launcher(self, *args, mason_bin, path):
        env = {"MASON_BIN": str(mason_bin), "PATH": path, "HOME": str(mason_bin)}
        return subprocess.run([str(LAUNCHER), *args], env=env, capture_output=True, text=True)

    def test_runs_the_mason_binary_with_its_args(self):
        with tempfile.TemporaryDirectory() as d:
            fake_binary(Path(d), "srv", "mason")
            r = self.run_launcher("srv", "--stdio", mason_bin=d, path="/usr/bin:/bin")
            self.assertEqual(r.returncode, 0)
            self.assertEqual(r.stdout.strip(), "mason --stdio")

    def test_falls_back_to_path(self):
        with tempfile.TemporaryDirectory() as mason, tempfile.TemporaryDirectory() as onpath:
            fake_binary(Path(onpath), "srv", "path")
            r = self.run_launcher("srv", mason_bin=mason, path=f"{onpath}:/usr/bin:/bin")
            self.assertEqual(r.stdout.strip(), "path")

    def test_missing_server_exits_127_with_a_hint(self):
        with tempfile.TemporaryDirectory() as d:
            r = self.run_launcher("srv", mason_bin=d, path="/usr/bin:/bin")
            self.assertEqual(r.returncode, 127)
            self.assertIn(":MasonInstall", r.stderr)


class LspConfigTest(unittest.TestCase):
    def setUp(self):
        self.servers = json.loads((ROOT / ".lsp.json").read_text())

    def test_every_server_starts_through_the_launcher(self):
        for name, cfg in self.servers.items():
            self.assertEqual(cfg["command"], "${CLAUDE_PLUGIN_ROOT}/libexec/mason", name)
            self.assertTrue(cfg["args"], name)

    def test_each_extension_has_one_server(self):
        seen = {}
        for name, cfg in self.servers.items():
            for ext in cfg["extensionToLanguage"]:
                self.assertNotIn(ext, seen, f"{ext} in {name} and {seen.get(ext)}")
                seen[ext] = name


class FirstLookupTest(unittest.TestCase):
    servers = fl.servers_by_extension(ROOT / ".lsp.json")

    def event(self, op="findReferences", path="/p/a.py", tool="LSP", files=3):
        return {"tool_name": tool, "session_id": "s1",
                "tool_input": {"operation": op, "filePath": path, "line": 1, "character": 1},
                "tool_response": {"operation": op, "fileCount": files}}

    def test_servers_come_from_lsp_json(self):
        self.assertEqual(self.servers[".py"], ("basedpyright", "basedpyright-langserver"))
        self.assertEqual(self.servers[".tsx"], ("vtsls", "vtsls"))

    def test_project_wide_lookups_name_their_server(self):
        self.assertEqual(fl.lookup(self.event(), self.servers),
                         ("findReferences", "basedpyright", "basedpyright-langserver"))
        self.assertEqual(fl.lookup(self.event(op="incomingCalls", path="/p/b.tsx"),
                                   self.servers)[1], "vtsls")

    def test_other_calls_are_ignored(self):
        for event in (self.event(op="hover"), self.event(tool="Grep"),
                      self.event(path="/p/Makefile"),
                      {**self.event(), "tool_response": "Error performing findReferences"}):
            self.assertIsNone(fl.lookup(event, self.servers))

    def test_state_is_one_line_per_server(self):
        with tempfile.TemporaryDirectory() as d:
            state = fl.state_file(Path(d), "pid12-345")
            self.assertEqual(fl.seen(state), set())
            fl.remember(state, "basedpyright")
            fl.remember(state, "vtsls")
            self.assertEqual(fl.seen(state), {"basedpyright", "vtsls"})

    def test_owner_without_proc_is_the_session(self):
        self.assertEqual(fl.owner_key({"session_id": "s1"}, None), "session-s1")

    def test_max_wait_is_bounded(self):
        for value, expected in (("5", 5), ("500", 80), ("-1", 0), ("60s", 60)):
            with unittest.mock.patch.dict(os.environ, {"MASON_LSP_MAX_WAIT": value}):
                self.assertEqual(fl.max_wait(), expected)

    def run_hook(self, event, data_dir):
        env = {**os.environ, "CLAUDE_PLUGIN_DATA": data_dir, "MASON_LSP_MAX_WAIT": "0"}
        return subprocess.run([sys.executable, str(HOOK)], input=json.dumps(event), env=env,
                              capture_output=True, text=True)

    def test_hook_notes_each_server_once(self):
        with tempfile.TemporaryDirectory() as d:
            first = self.run_hook(self.event(), d)
            again = self.run_hook(self.event(op="incomingCalls", path="/p/c.pyi"), d)
            other = self.run_hook(self.event(path="/p/b.ts"), d)
            out = json.loads(first.stdout)["hookSpecificOutput"]
            self.assertEqual(out["hookEventName"], "PostToolUse")
            self.assertIn("basedpyright language server", out["additionalContext"])
            self.assertIn("Repeat the call", out["additionalContext"])
            self.assertEqual(again.stdout, "")
            self.assertIn("vtsls", json.loads(other.stdout)["hookSpecificOutput"]["additionalContext"])


    def test_hook_survives_a_state_folder_it_cant_write(self):
        with tempfile.TemporaryDirectory() as d:
            blocker = Path(d) / "file"
            blocker.write_text("")
            self.assertFalse(fl.remember(blocker / "seen" / "x", "basedpyright"))
            self.assertEqual(fl.seen(blocker / "seen" / "x"), set())
            done = self.run_hook(self.event(), str(blocker))
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn("Repeat the call", done.stdout)


class WaitTest(unittest.TestCase):
    def fake(self, ticks_per_second):
        """A clock, a sleep and per-process CPU counters following ticks_per_second(t)."""
        state = {"t": 0.0, "ticks": 0.0}

        def sleep(s):
            state["ticks"] += ticks_per_second(state["t"]) * s
            state["t"] += s

        return (lambda: {1: state["ticks"]}), sleep, (lambda: state["t"])

    def test_waits_until_the_server_goes_quiet(self):
        ticks, sleep, clock = self.fake(lambda t: 100 if t < 10 else 1)
        self.assertEqual(fl.wait_until_idle(ticks, sleep, clock, hz=100, max_wait=60), 12)

    def test_gives_up_after_max_wait(self):
        ticks, sleep, clock = self.fake(lambda t: 100)
        self.assertEqual(fl.wait_until_idle(ticks, sleep, clock, hz=100, max_wait=5), 5)

    def test_a_new_process_counts_as_busy_and_an_exited_one_as_nothing(self):
        readings = iter([{1: 50}, {1: 50, 2: 900}, {1: 50}, {1: 50}, {1: 50}])
        t = {"now": 0.0}
        waited = fl.wait_until_idle(lambda: next(readings), lambda s: t.update(now=t["now"] + s),
                                    lambda: t["now"], hz=100, max_wait=60)
        self.assertEqual(waited, 3)

    def test_finds_the_claude_process(self):
        self.assertTrue(fl.is_claude(["/opt/claude-code/bin/claude", "-p", "hi"]))
        self.assertTrue(fl.is_claude(["node", "--max-old-space-size=8192",
                                      "/x/@anthropic-ai/claude-code/cli.js"]))
        self.assertFalse(fl.is_claude(["/bin/sh", "-c", "python3 /home/u/.claude/x.py"]))


if __name__ == "__main__":
    unittest.main()
