"""The grep nudge: which commands count as a search for one identifier, and once a session."""

import io
import json
import os
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import grep_nudge  # noqa: E402


def name_of(command):
    args = grep_nudge.first_search(command)
    found = grep_nudge.parse(args) if args else None
    return found[0] if found else None


class IdentifierTest(unittest.TestCase):
    def test_bare_identifiers(self):
        for cmd in ["grep foo_bar", "grep -rn first_lookup src/", "rg MyClass", "rg -w -t py handler",
                    "grep -e remember scripts/state.py", "cd x && grep -rn parse .", "grep -- main"]:
            self.assertIsNotNone(name_of(cmd), cmd)

    def test_not_identifiers(self):
        for cmd in ["grep 'two words' .", "grep 'a.*b' .", "grep -rn 'def foo' .", "grep 'foo(' x", "grep -E 'a|b' .",
                    "grep ab .", "grep 'with-dash' .", "ls", "echo grep foo", "cat f | grep foo",
                    "git log | grep foo", "grep"]:
            self.assertIsNone(name_of(cmd), cmd)

    def test_value_flags_are_skipped(self):
        self.assertEqual(name_of("rg -g '*.py' -A 3 needle"), "needle")

    def test_long_regexp_with_equals(self):
        self.assertEqual(name_of("grep --regexp=needle src/"), "needle")
        self.assertIsNone(name_of("grep --regexp='two words' src/"))

    def test_pattern_from_a_file_is_not_a_name(self):
        for cmd in ["grep -f patterns.txt src/", "grep --file=patterns.txt src/", "rg -f patterns.txt src/"]:
            self.assertIsNone(name_of(cmd), cmd)

    def test_several_patterns_are_not_one_name(self):
        self.assertIsNone(name_of("grep -e foo_a -e foo_b src/"))

    def test_capital_t_takes_a_value_in_rg_only(self):
        self.assertEqual(name_of("grep -T needle src/"), "needle")
        self.assertEqual(name_of("rg -T json needle"), "needle")
        self.assertEqual(name_of("rg -r replacement needle"), "needle")


class HookTest(unittest.TestCase):
    def run_hook(self, command, session="s1", cwd=None, data=None, installed=True):
        event = {"tool_name": "Bash", "tool_input": {"command": command}, "session_id": session,
                 "cwd": cwd or str(ROOT)}
        out = io.StringIO()
        with unittest.mock.patch.dict(os.environ, {"CLAUDE_PLUGIN_DATA": data}), \
                unittest.mock.patch("sys.stdin", io.StringIO(json.dumps(event))), \
                unittest.mock.patch("sys.stdout", out), \
                unittest.mock.patch.object(grep_nudge.languages, "installed", return_value=installed):
            grep_nudge.main()
        return out.getvalue()

    def test_says_once_per_session(self):
        with tempfile.TemporaryDirectory() as d:
            first = self.run_hook("grep -rn remember scripts/", data=d)
            self.assertIn("findReferences", json.loads(first)["hookSpecificOutput"]["additionalContext"])
            self.assertEqual(self.run_hook("grep -rn other_name .", data=d), "")
            self.assertNotEqual(self.run_hook("grep -rn other_name .", session="s2", data=d), "")

    def test_files_outside_covered_languages(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(self.run_hook("grep foo notes.md", data=d), "")
            self.assertNotEqual(self.run_hook("grep foo state.py", data=d), "")

    def test_a_file_whose_server_is_not_installed_gets_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(self.run_hook("grep foo state.py", data=d, installed=False), "")

    def test_file_extensions_are_case_insensitive(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertNotEqual(self.run_hook("grep foo STATE.PY", data=d), "")

    def test_a_project_without_code_is_surveyed_once_per_session(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as empty, \
                unittest.mock.patch.object(grep_nudge.languages, "survey",
                                           wraps=grep_nudge.languages.survey) as survey:
            self.run_hook("grep -rn foo .", cwd=empty, data=d)
            self.run_hook("grep -rn bar .", cwd=empty, data=d)
            self.assertEqual(survey.call_count, 1)
            self.assertNotEqual(self.run_hook("grep -rn bar .", session="s2", data=d, cwd=str(ROOT)), "")

    def test_project_without_covered_code(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as empty:
            self.assertEqual(self.run_hook("grep -rn foo .", cwd=empty, data=d), "")


class HooksJsonTest(unittest.TestCase):
    def test_the_nudge_runs_after_bash_only(self):
        hooks = json.loads((ROOT / "hooks" / "hooks.json").read_text())["hooks"]["PostToolUse"]
        groups = [g["matcher"] for g in hooks
                  if any("grep_nudge.py" in " ".join(h["args"]) for h in g["hooks"])]
        self.assertEqual(groups, ["Bash"])


if __name__ == "__main__":
    unittest.main()
