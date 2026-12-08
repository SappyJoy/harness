import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import start_cost  # noqa: E402


def assistant(usage_in, *uses):
    content = [{"type": "tool_use", "id": i, "name": n, "input": inp} for i, n, inp in uses]
    return {"type": "assistant", "message": {"usage": {"input_tokens": usage_in}, "content": content}}


def result(tool_id, chars):
    block = {"type": "tool_result", "tool_use_id": tool_id, "content": "x" * chars}
    return {"type": "user", "message": {"content": [block]}}


def skill(name, chars):
    text = f"Base directory for this skill: /p/skills/{name}\n" + "y" * chars
    return {"type": "user", "message": {"content": [{"type": "text", "text": text}]}}


class StartCost(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.project = self.tmp / "proj"
        self.project.mkdir()
        self.accounts = self.tmp / "accounts"

    def runner(self, name, entries, agent="milestone-flow:runner"):
        folder = self.accounts / start_cost.slug(self.project) / "s1" / "subagents"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"agent-{name}.jsonl").write_text("\n".join(map(json.dumps, entries)))
        (folder / f"agent-{name}.meta.json").write_text(json.dumps({"agentType": agent}))

    def test_reads_before_the_first_edit_by_kind(self):
        self.runner("aaaaaaaa1", [
            assistant(30000,
                      ("1", "Read", {"file_path": "/p/.agent/decisions.md"}),
                      ("2", "Read", {"file_path": "/p/src/app.py"}),
                      ("3", "Read", {"file_path": "/p/CLAUDE.md"}),
                      ("4", "Read", {"file_path": "/p/.agent/milestones/M1-x.md"})),
            result("1", 4000), result("2", 8000), result("3", 400), result("4", 800),
            skill("layout", 1200),
            assistant(30500, ("7", "Edit", {"file_path": "/p/ROADMAP.md"})),
            {"type": "attachment", "attachment": {"type": "nested_memory",
             "content": {"content": "n" * 800}}},
            assistant(31000, ("5", "Edit", {"file_path": "/p/src/app.py"}),
                      ("8", "Read", {"file_path": "/p/src/late.py"})),
            result("8", 40000),
            assistant(45000),
        ])
        [row] = start_cost.runners(self.project, [self.accounts])
        self.assertEqual(row["start"], 30000)
        self.assertEqual(row["peak"], 45000)
        self.assertEqual(
            row["read"],
            {"skills": 312, "decisions": 1000, "milestone": 200, "flow": 0, "claude": 300, "code": 2000},
        )

    def test_a_description_that_names_the_runner_is_not_a_runner(self):
        self.runner("dddddddd1", [assistant(100)], agent="general-purpose")
        meta = next(self.accounts.rglob("agent-dddddddd1.meta.json"))
        meta.write_text(json.dumps({"agentType": "general-purpose", "description": "milestone-flow:runner"}))
        self.assertEqual(start_cost.runners(self.project, [self.accounts]), [])

    def test_other_agents_are_not_runners(self):
        self.runner("bbbbbbbb1", [assistant(100)], agent="general-purpose")
        self.assertEqual(start_cost.runners(self.project, [self.accounts]), [])

    def test_render_ends_with_the_medians(self):
        for n, start in enumerate((10000, 30000, 50000)):
            self.runner(f"cccccccc{n}", [assistant(start)])
        out = start_cost.render(start_cost.runners(self.project, [self.accounts]))
        self.assertIn("3 runners", out)
        self.assertRegex(out.splitlines()[-1], r"^median\s+30000")

    def test_no_runners(self):
        self.assertEqual(start_cost.render([]), "no runner transcripts found")


if __name__ == "__main__":
    unittest.main()
