import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import start_cost  # noqa: E402


def assistant(usage_in, *uses):
    parts = [{"functionCall": {"id": i, "name": n, "args": inp}} for i, n, inp in uses]
    return {"type": "assistant", "usageMetadata": {"promptTokenCount": usage_in},
            "message": {"role": "model", "parts": parts}}


def result(tool_id, chars):
    response = {"functionResponse": {"id": tool_id, "name": "read_file", "response": {"output": "x" * chars}}}
    return {"type": "tool_result", "provenance": "tool_result", "message": {"role": "user", "parts": [response]}}


def skill(name, chars):
    # in 0.x the skill text arrives as the skill tool's result, not a user message
    text = f"Base directory for this skill: /p/skills/{name}\n" + "y" * chars
    response = {"functionResponse": {"id": "skill_1", "name": "skill", "response": {"output": text}}}
    return {"type": "tool_result", "provenance": "tool_result", "message": {"role": "user", "parts": [response]}}


class StartCost(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.project = self.tmp / "proj"
        self.project.mkdir()
        self.accounts = self.tmp / "accounts"

    def runner(self, name, entries, agent="milestone-flow:runner"):
        folder = self.accounts / start_cost.slug(self.project) / "subagents" / "s1"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"agent-{name}.jsonl").write_text("\n".join(map(json.dumps, entries)))
        (folder / f"agent-{name}.meta.json").write_text(json.dumps({"agentType": agent}))

    def test_reads_before_the_first_edit_by_kind(self):
        self.runner("aaaaaaaa1", [
            assistant(30000,
                      ("1", "read_file", {"file_path": "/p/.agent/decisions.md"}),
                      ("2", "read_file", {"file_path": "/p/src/app.py"}),
                      ("3", "read_file", {"file_path": "/p/AGENTS.md"}),
                      ("4", "read_file", {"file_path": "/p/.agent/milestones/M1-x.md"})),
            result("1", 4000), result("2", 8000), result("3", 400), result("4", 800),
            skill("layout", 1200),
            assistant(30500, ("7", "edit", {"file_path": "/p/ROADMAP.md"})),
            # injected context (an AGENTS.md notice): no longer counted as a read
            {"type": "user", "provenance": "context",
             "message": {"role": "user", "parts": [{"text": "n" * 800}]}},
            assistant(31000, ("5", "edit", {"file_path": "/p/src/app.py"}),
                      ("8", "read_file", {"file_path": "/p/src/late.py"})),
            result("8", 40000),
            assistant(45000),
        ])
        [row] = start_cost.runners(self.project, [self.accounts])
        self.assertEqual(row["start"], 30000)
        self.assertEqual(row["peak"], 45000)
        self.assertEqual(
            row["read"],
            {"skills": 312, "decisions": 1000, "milestone": 200, "flow": 0, "agents": 100, "code": 2000},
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
