import unittest
from pathlib import Path

SKILLS_DIR = Path(__file__).resolve().parents[1] / "skills"
LAYOUT_SKILL = SKILLS_DIR / "layout" / "SKILL.md"
ROADMAP_SKILL = SKILLS_DIR / "roadmap" / "SKILL.md"


class MilestoneSizingTest(unittest.TestCase):
    def test_layout_defines_long_horizon_vertical_sizing_and_merge_split_rules(self):
        text = LAYOUT_SKILL.read_text(encoding="utf-8")
        self.assertIn("## Milestone sizing", text)
        self.assertIn("Artificial Analysis Coding Agent Index", text)
        self.assertIn("**Merge**", text)
        self.assertIn("**Split**", text)

    def test_roadmap_references_milestone_sizing_instead_of_single_session_sizing(self):
        text = ROADMAP_SKILL.read_text(encoding="utf-8")
        self.assertIn("**Milestone sizing**", text)
        self.assertIn("AA-Coding-Agent-Index", text)
        self.assertNotIn("fits one focused session", text)


if __name__ == "__main__":
    unittest.main()
