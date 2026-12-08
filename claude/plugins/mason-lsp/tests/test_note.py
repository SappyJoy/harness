"""The note on the project's languages at session and subagent start, the note on a
server that isn't installed, and the state files the hooks keep."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import languages  # noqa: E402
import missing_server  # noqa: E402
import note  # noqa: E402
import state  # noqa: E402
import switches  # noqa: E402


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                          text=True).stdout


def make_repo(d: str, files: dict[str, str]) -> Path:
    root = Path(d) / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    git(root, "add", "-A")
    git(root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "init")
    return root


def run_script(name: str, event: dict, env: dict) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPTS / name)], input=json.dumps(event),
                          env={**os.environ, **env}, capture_output=True, text=True, timeout=60)


class SwitchesTest(unittest.TestCase):
    def test_default_and_overrides(self):
        with unittest.mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MASON_LSP_NOTE", None)
            self.assertEqual(switches.on("NOTE"), switches.DEFAULTS["NOTE"])
        for value, expected in (("1", True), ("on", True), ("0", False), ("off", False), ("", False)):
            with unittest.mock.patch.dict(os.environ, {"MASON_LSP_NOTE": value}):
                self.assertIs(switches.on("NOTE"), expected, value)

    def test_shipped_defaults(self):
        # benchmark note:
        # gets LSP used, the type-error check costs time and caught nothing
        self.assertEqual(switches.DEFAULTS, {"NOTE": True, "AFTER_EDIT": False})


class LanguagesTest(unittest.TestCase):
    known = languages.servers(ROOT / ".lsp.json")

    def test_ready_missing_and_uncovered(self):
        files = ["a.py", "b.py", "c.ts", "d.js", "e.go", "f.java", "g.ets", "README.md"]
        found = languages.survey(files, self.known, is_installed=lambda b: b != "gopls")
        self.assertEqual([(lang.name, lang.files) for lang in found.ready],
                         [("Python", 2), ("TypeScript and JavaScript", 2)])
        self.assertEqual([(lang.name, lang.server.package) for lang in found.missing], [("Go", "gopls")])
        self.assertEqual([lang.name for lang in found.uncovered], ["Java"])

    def test_package_names(self):
        by_name = {s.name: s for s in self.known}
        self.assertEqual(by_name["basedpyright"].package, "basedpyright")
        self.assertEqual(by_name["vtsls"].package, "vtsls")


class NoteTest(unittest.TestCase):
    def survey(self, *files, installed=lambda b: True):
        return languages.survey(list(files), languages.servers(ROOT / ".lsp.json"), installed)

    def test_ready_languages_get_the_instruction(self):
        text = note.render(self.survey("a.py", "b.tsx"))
        self.assertIn("Python (basedpyright, 1 file)", text)
        self.assertIn("findReferences", text)
        self.assertIn("select:LSP", text)

    def test_missing_server_and_uncovered_language(self):
        text = note.render(self.survey("a.go", "b.rb", "c.swift", installed=lambda b: False))
        self.assertIn(":MasonInstall gopls", text)
        self.assertIn("mason package `ruby-lsp`", text)
        self.assertNotIn("Swift", text)  # mason has no server for it
        self.assertNotIn("Use LSP", text)

    def test_no_code_no_note(self):
        self.assertIsNone(note.render(self.survey("README.md")))

    def test_hook_answers_its_event_only_when_on(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_repo(d, {"a.py": "x = 1\n"})
            event = {"hook_event_name": "SubagentStart", "cwd": str(root)}
            on = run_script("note.py", event, {"MASON_LSP_NOTE": "1"})
            out = json.loads(on.stdout)["hookSpecificOutput"]
            self.assertEqual(out["hookEventName"], "SubagentStart")
            off = run_script("note.py", event, {"MASON_LSP_NOTE": "0"})
            self.assertEqual(off.stdout, "")


class MissingServerTest(unittest.TestCase):
    def test_names_the_crashed_server(self):
        error = 'LSP server plugin:mason-lsp:gopls crashed with exit code 127'
        event = {"tool_name": "LSP", "error": error, "hook_event_name": "PostToolUseFailure"}
        self.assertEqual(missing_server.missing_server(event), "gopls")
        out = json.loads(run_script("missing_server.py", event, {}).stdout)["hookSpecificOutput"]
        self.assertEqual(out["hookEventName"], "PostToolUseFailure")
        self.assertIn(":MasonInstall gopls", out["additionalContext"])

    def test_other_errors_are_ignored(self):
        for event in ({"tool_name": "LSP", "error": "No server for .md"},
                      {"tool_name": "Bash", "error": "plugin:mason-lsp:gopls crashed with exit code 127"},
                      {"tool_name": "LSP", "error": "plugin:mason-lsp:gopls crashed with exit code 1"}):
            self.assertIsNone(missing_server.missing_server(event))


class StateTest(unittest.TestCase):
    def test_round_trip_and_an_unwritable_folder(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "x" / "s.json"
            self.assertTrue(state.write_json(path, {"a": [1]}))
            self.assertEqual(state.read_json(path, None), {"a": [1]})
            blocker = Path(d) / "file"
            blocker.write_text("")
            self.assertFalse(state.write_json(blocker / "s.json", 1))
            self.assertEqual(state.read_json(blocker / "s.json", "default"), "default")


if __name__ == "__main__":
    unittest.main()
