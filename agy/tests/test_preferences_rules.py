import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PREFS_AGENTS = ROOT / "plugins" / "preferences" / "rules" / "AGENTS.md"
MF_ROOT = ROOT / "plugins" / "milestone-flow"
SKILLS = MF_ROOT / "skills"


class PreferencesPagesContractTest(unittest.TestCase):
    def test_pages_uses_static_reports_and_loopback_screenshots(self):
        text = PREFS_AGENTS.read_text(encoding="utf-8")
        pages = text.split("## Pages", 1)[1].split("## ", 1)[0]

        self.assertIn("<repo>/reports/<name>.html", pages)
        self.assertIn("10000–10100", pages)
        self.assertIn("persistent running apps", pages)
        self.assertIn("[[apps]]", pages)
        self.assertIn(".agent/project.toml", pages)
        self.assertIn("http://127.0.0.1:<port>/", pages)
        self.assertIn("Playwright MCP", pages)
        self.assertIn("think/page.py", pages)


class BookWorkflowAlignmentTest(unittest.TestCase):
    def test_layout_milestone_and_book_skills_align_on_book_and_project_toml(self):
        book = (SKILLS / "book" / "SKILL.md").read_text(encoding="utf-8")
        layout = (SKILLS / "layout" / "SKILL.md").read_text(encoding="utf-8")
        milestone = (SKILLS / "milestone" / "SKILL.md").read_text(encoding="utf-8")
        gate = (SKILLS / "gate" / "SKILL.md").read_text(encoding="utf-8")
        wrap = (SKILLS / "wrap" / "SKILL.md").read_text(encoding="utf-8")
        plugin = json.loads((MF_ROOT / "plugin.json").read_text(encoding="utf-8"))
        root_map = (ROOT / "AGENTS.md").read_text(encoding="utf-8")

        for mode in ("### Update", "### Seed", "### Catch-up", "### Write"):
            self.assertIn(mode, book)
        for key in ("title", "date", "milestone", "summary", "cover", "tags", "lang"):
            self.assertIn(f"`{key}`", book)
        self.assertIn("book_lang", book)
        self.assertIn("check_book.py", book)
        self.assertIn("book/glossary.md", book)
        self.assertIn("```mermaid", book)

        self.assertIn("## .agent/project.toml", layout)
        for field in ("image", "book_lang", "[[apps]]", "[[reports]]", "[theme]"):
            self.assertIn(field, layout)
        self.assertIn('header_style = "broadsheet"', layout)
        self.assertNotIn('header_style = "editorial"', layout)
        self.assertIn("`book/`", layout)

        self.assertIn("`book/`", milestone)
        self.assertIn("**Project book:**", milestone)
        self.assertIn("check_book.py", milestone)

        self.assertIn("book/", gate)
        self.assertIn("book/", wrap)
        self.assertIn("milestone-flow:book", wrap)
        self.assertIn("project book", plugin["description"].lower())
        self.assertIn("check_book.py", root_map)
        self.assertIn(".agent/project.toml", root_map)


if __name__ == "__main__":
    unittest.main()
