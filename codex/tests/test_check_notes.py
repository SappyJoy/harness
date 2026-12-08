import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "plugins" / "milestone-flow" / "skills" / "notes" / "check_notes.py"
sys.path.insert(0, str(SCRIPT.parent))

import check_notes as cn


class CheckNotesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.notes = Path(self.tmp.name) / "notes"
        self.notes.mkdir()
        self.write("index.md", "# Project\n\nSee [[Shell]] and [[Use fish|why fish]].\n")
        self.write("Shell.md", "# Shell\n\nfish. Why: [[Use fish]]. Back: [[index]].\n")
        self.write("decisions/Use fish.md", "# Use fish\n\nFor [[Shell]].\n\n## Why\n")

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, text):
        path = self.notes / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def test_good_notes_have_no_problems(self):
        self.assertEqual(cn.problems(self.notes), [])

    def test_missing_index(self):
        (self.notes / "index.md").unlink()
        self.assertIn("index.md is missing", cn.problems(self.notes))

    def test_broken_link(self):
        self.write("Shell.md", "# Shell\n\n[[Use fish]], [[Fish keys]], [[index]].\n")
        self.assertEqual(cn.problems(self.notes), ["Shell.md: [[Fish keys]] leads nowhere"])

    def test_links_by_path_and_with_md_resolve(self):
        self.write("Shell.md", "# Shell\n\n[[decisions/Use fish]], [[index.md]].\n")
        self.assertEqual(cn.problems(self.notes), [])

    def test_links_match_case_as_quartz_does(self):
        self.write("Shell.md", "# Shell\n\n[[use fish]] [[Use fish]] [[index]]\n")
        self.assertEqual(cn.problems(self.notes), ["Shell.md: [[use fish]] leads nowhere"])

    def test_a_path_starts_at_the_notes_folder(self):
        self.write("Shell.md", "# Shell\n\n[[nowhere/Use fish]] [[Use fish]] [[index]]\n")
        self.assertEqual(cn.problems(self.notes), ["Shell.md: [[nowhere/Use fish]] leads nowhere"])

    def test_escaped_pipe_in_a_table(self):
        self.write("index.md", "# Project\n\n| Note | What |\n|---|---|\n| [[Shell\\|the shell]] | fish |\n"
                   "| [[Use fish#Why\\|why]] | |\n")
        self.assertEqual(cn.problems(self.notes), [])

    def test_bare_pipe_in_a_table(self):
        self.write("index.md", "# Project\n\n| Note | What |\n|---|---|\n| [[Shell|the shell]] | fish |\n"
                   "| [[Use fish]] | [[Shell]] or [[Use fish|this]] |\n")
        self.assertEqual(cn.problems(self.notes), [
            "index.md: [[Shell|the shell]] in a table needs \\| for its pipe",
            "index.md: [[Use fish|this]] in a table needs \\| for its pipe"])

    def test_headings_as_markdown_reads_them(self):
        self.write("decisions/Use fish.md", "# Use fish\n\n[[Shell]]\n\n```sh\n# In code\n```\n#\n"
                   "## Why ##\n   ## How `fish` starts\n")
        self.write("Shell.md", "# Shell\n\n[[Use fish#Why]] [[Use fish#How `fish` starts|how]] "
                   "[[Use fish#In code]] [[Use fish# Why]] [[index]]\n")
        self.assertEqual(cn.problems(self.notes), [
            "Shell.md: [[Use fish#In code]] has no such heading",
            "Shell.md: [[Use fish# Why]] has no such heading"])

    def test_heading_links(self):
        self.write("Shell.md", "# Shell\n\n[[Use fish#Why]] [[Use fish#why|it]] [[Use fish#How]] [[#Keys]]\n"
                   "[[#Nope]] [[index]]\n\n## Keys\n")
        self.assertEqual(cn.problems(self.notes), [
            "Shell.md: [[Use fish#How]] has no such heading",
            "Shell.md: [[#Nope]] has no such heading"])

    def test_embedded_file_resolves(self):
        self.write("assets/map.png", "")
        self.write("Shell.md", "# Shell\n\n![[map.png]] [[Use fish]] [[index]]\n")
        self.assertEqual(cn.problems(self.notes), [])

    def test_a_doc_links_by_its_path_from_the_repo(self):
        repo = self.notes.parent
        (repo / "docs").mkdir()
        (repo / "docs" / "guide.md").write_text("# Guide\n")
        (repo / "README.md").write_text("# Readme\n")
        self.write("Shell.md", "# Shell\n\n[[docs/guide|the guide]] [[README]] [[Use fish]] [[index]]\n")
        self.assertEqual(cn.problems(self.notes), [])

    def test_docs_notes_does_not_serve_lead_nowhere(self):
        repo = self.notes.parent
        (repo / ".agent").mkdir()
        (repo / ".agent" / "plan.md").write_text("")
        (repo / "CLAUDE.md").write_text("")
        self.write("Shell.md", "# Shell\n\n[[.agent/plan]] [[CLAUDE]] [[docs/gone]] [[Use fish]] [[index]]\n")
        self.assertEqual(cn.problems(self.notes), [
            "Shell.md: [[.agent/plan]] leads nowhere",
            "Shell.md: [[CLAUDE]] leads nowhere",
            "Shell.md: [[docs/gone]] leads nowhere",
        ])

    def test_a_link_to_a_doc_alone_is_a_dead_end(self):
        (self.notes.parent / "README.md").write_text("# Readme\n")
        self.write("Shell.md", "# Shell\n\n[[README]]\n")
        self.assertIn("Shell.md: links to no other note", cn.problems(self.notes))

    def test_an_embed_needs_a_unique_name(self):
        self.write("assets/map.png", "")
        self.write("journal/assets/map.png", "")
        self.write("Shell.md", "# Shell\n\n![[map.png]] [[Use fish]] [[index]]\n")
        self.assertEqual(cn.problems(self.notes), ["Shell.md: [[map.png]]: two files have that name"])

    def test_a_markdown_image_with_a_path_breaks_in_the_browser(self):
        self.write("assets/map.png", "")
        self.write("Shell.md", "# Shell\n\n![map](assets/map.png) ![logo](https://x.org/a.png) [[Use fish]] [[index]]\n")
        self.assertEqual(cn.problems(self.notes), [
            "Shell.md: ![](assets/map.png): embed images as ![[map.png]]",
        ])

    def test_code_is_not_links(self):
        self.write(
            "Shell.md",
            "# Shell\n\n[[index]] [[Use fish]] `[[nope]]`\n\n```mermaid\ngraph LR\n  A[[Sub]] --> B\n```\n",
        )
        self.assertEqual(cn.problems(self.notes), [])

    def test_a_fence_ends_only_with_its_own_kind(self):
        self.write(
            "Shell.md",
            "# Shell\n\n[[index]] [[Use fish]]\n\n````md\n```\n[[nope]]\n```\n````\n\n"
            "```sh\n~~~\n```py\n[[nope]]\n```\n[[Gone]]\n\n```inline``` [[Gone too]]\n",
        )
        self.assertEqual(cn.problems(self.notes), [
            "Shell.md: [[Gone]] leads nowhere",
            "Shell.md: [[Gone too]] leads nowhere",
        ])

    def test_notes_the_index_cannot_reach(self):
        self.write("A.md", "# A\n\n[[B]]\n")
        self.write("B.md", "# B\n\n[[A]]\n")
        self.assertEqual(cn.problems(self.notes), [
            "A.md: can't be reached from the index",
            "B.md: can't be reached from the index",
        ])

    def test_orphan(self):
        self.write("Editor.md", "# Editor\n\nnvim, next to [[Shell]].\n")
        self.assertEqual(cn.problems(self.notes), ["Editor.md: no note links to it"])

    def test_self_link_does_not_count(self):
        self.write("Editor.md", "# Editor\n\n[[Editor]] and [[Shell]].\n")
        self.assertEqual(cn.problems(self.notes), ["Editor.md: no note links to it"])

    def test_dead_end(self):
        self.write("Shell.md", "# Shell\n\nfish.\n")
        self.assertIn("Shell.md: links to no other note", cn.problems(self.notes))

    def test_title_must_match_file_name(self):
        self.write("Shell.md", "# The shell\n\n[[Use fish]] [[index]]\n")
        self.assertEqual(cn.problems(self.notes), ["Shell.md: first line should be '# Shell'"])

    def test_index_title_is_free(self):
        self.write("index.md", "# workstation-setup\n\n[[Shell]] [[Use fish]]\n")
        self.assertEqual(cn.problems(self.notes), [])

    def test_frontmatter(self):
        self.write("Shell.md", "---\ntags: []\n---\n# Shell\n\n[[Use fish]] [[index]]\n")
        self.assertIn("Shell.md: has frontmatter", cn.problems(self.notes))

    def test_too_long(self):
        self.write("Shell.md", "# Shell\n\n[[Use fish]] [[index]]\n" + "line\n" * 60)
        self.assertEqual(cn.problems(self.notes), ["Shell.md: 63 lines, more than 60"])

    def test_a_name_two_notes_have_is_the_one_at_the_top(self):
        self.write("journal/Shell.md", "# Shell\n\n[[index]]\n")
        self.assertEqual(cn.problems(self.notes), [
            "journal/Shell.md: another note has the name Shell",
            "journal/Shell.md: no note links to it",
        ])

    def test_same_name_twice(self):
        self.write("journal/Shell.md", "# Shell\n\n[[index]]\n")
        self.assertIn("journal/Shell.md: another note has the name Shell", cn.problems(self.notes))

    def test_cli(self):
        ok = subprocess.run([sys.executable, SCRIPT, self.notes], capture_output=True, text=True, check=False)
        self.assertEqual((ok.returncode, ok.stdout), (0, "3 notes, no problems\n"))
        self.write("Shell.md", "# Shell\n\n[[Nope]] [[Use fish]] [[index]]\n")
        bad = subprocess.run([sys.executable, SCRIPT, self.notes], capture_output=True, text=True, check=False)
        self.assertEqual((bad.returncode, bad.stdout), (1, "Shell.md: [[Nope]] leads nowhere\n"))


if __name__ == "__main__":
    unittest.main()
