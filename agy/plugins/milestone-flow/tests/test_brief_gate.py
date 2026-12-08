import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "brief_gate.py"


def run(cwd, tool, path, env=None):
    e = {k: v for k, v in os.environ.items() if k != "MILESTONE_FLOW_NO_BRIEF"}
    e.update(env or {})
    payload = {
        "hookEventName": "PreToolUse",
        "cwd": str(cwd),
        "toolCall": {"name": tool, "args": {"Path": str(path)}},
    }
    p = subprocess.run(
        [sys.executable, str(SCRIPT)], capture_output=True, text=True, env=e,
        input=json.dumps(payload))
    return json.loads(p.stdout)["decision"] if p.stdout else None


class BriefGateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_empty_project_blocks_first_source_file(self):
        self.assertEqual(run(self.root, "write_file", self.root / "app.py"), "deny")

    def test_docs_and_config_allowed(self):
        for name in ("README.md", "ROADMAP.md", "pyproject.toml", "briefs/x.md"):
            self.assertIsNone(run(self.root, "write_file", self.root / name), name)

    def test_source_files_in_skipped_folders_are_not_the_gates_business(self):
        for name in (".agent/review/M1/demo.sh", ".agents/hooks/x.py", ".claude/hooks/x.py", "build/gen.py"):
            self.assertIsNone(run(self.root, "write_file", self.root / name), name)

    def test_code_allowed_once_a_brief_exists(self):
        (self.root / "briefs").mkdir()
        (self.root / "briefs" / "x.md").write_text("brief")
        self.assertIsNone(run(self.root, "write_file", self.root / "app.py"))

    def test_project_with_code_never_blocks(self):
        (self.root / "old.py").write_text("x = 1\n")
        self.assertIsNone(run(self.root, "write_file", self.root / "new.py"))
        self.assertIsNone(run(self.root, "edit_file", self.root / "old.py"))

    def test_way_past(self):
        self.assertIsNone(run(self.root, "write_file", self.root / "app.py", {"MILESTONE_FLOW_NO_BRIEF": "1"}))
        (self.root / ".no-brief").write_text("")
        self.assertIsNone(run(self.root, "write_file", self.root / "app.py"))

    def test_other_tools_and_non_git_dirs_ignored(self):
        self.assertIsNone(run(self.root, "read_file", self.root / "app.py"))
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(run(d, "write_file", Path(d) / "app.py"))


if __name__ == "__main__":
    unittest.main()
