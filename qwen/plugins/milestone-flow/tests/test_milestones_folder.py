import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import board  # noqa: E402
import inbox_watch  # noqa: E402

REPO = Path(__file__).resolve().parents[3]


def git(root, *args):
    subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                   check=True, capture_output=True)


class EmptyNextTest(unittest.TestCase):
    def test_project_is_seen_after_its_last_milestone_is_archived(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            git(root, "init", "-q")
            (root / "ROADMAP.md").write_text("# P\n")
            (root / ".agent" / "milestones").mkdir(parents=True)
            (root / ".agent" / "archive").mkdir()
            (root / ".agent" / "milestones" / ".gitkeep").touch()
            (root / ".agent" / "milestones" / "M1-x.md").write_text("# M1 X\n")
            git(root, "add", "-A")
            git(root, "commit", "-qm", "start")
            git(root, "mv", ".agent/milestones/M1-x.md", ".agent/archive/M1-x.md")
            git(root, "commit", "-qm", "archive")
            subprocess.run(["git", "-C", str(root), "clean", "-fdxq"], check=True)  # a fresh checkout
            self.assertTrue(board.uses_method(root))
            self.assertTrue(inbox_watch.uses_method(root))



if __name__ == "__main__":
    unittest.main()
