import importlib.util
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "plugins/milestone-flow/hooks/brief_gate.py"
SPEC = importlib.util.spec_from_file_location("brief_gate", SCRIPT)
GATE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(GATE)


class BriefGateTests(unittest.TestCase):
    def test_first_source_needs_brief_but_not_after_brief(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / ".agent/milestones").mkdir(parents=True)
            (root / "ROADMAP.md").write_text("# Example\n")
            event = {"cwd": str(root), "tool_name": "apply_patch",
                     "tool_input": {"command": "*** Begin Patch\n*** Add File: src/app.py\n+x\n*** End Patch"}}
            self.assertIn("briefs/", GATE.reason(event))
            (root / "briefs").mkdir()
            (root / "briefs/project.md").write_text("# Target\n")
            self.assertIsNone(GATE.reason(event))

    def test_does_not_block_edits_to_existing_source(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / ".agent/milestones").mkdir(parents=True)
            (root / "ROADMAP.md").write_text("# Example\n")
            (root / "app.py").write_text("print(1)\n")
            event = {"cwd": str(root), "tool_name": "apply_patch",
                     "tool_input": {"command": "*** Add File: second.py"}}
            self.assertIsNone(GATE.reason(event))


if __name__ == "__main__":
    unittest.main()
