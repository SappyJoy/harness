import re
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
AGENTS_DIR = PLUGIN_ROOT / "agents"
SKILLS_DIR = PLUGIN_ROOT / "skills"
MILESTONE_SKILL = SKILLS_DIR / "milestone" / "SKILL.md"
THINK_SKILL = SKILLS_DIR / "think" / "SKILL.md"
GATE_SKILL = SKILLS_DIR / "gate" / "SKILL.md"
NOTES_SKILL = SKILLS_DIR / "notes" / "SKILL.md"
PREFS_AGENTS = PLUGIN_ROOT.parent / "preferences" / "rules" / "AGENTS.md"
VALID_MODEL_TIERS = {"inherit", "flash_lite", "flash", "pro"}


def parse_frontmatter(path: Path) -> dict[str, object]:
    text = path.read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    if not m:
        raise AssertionError(f"{path} missing YAML frontmatter")
    data: dict[str, object] = {}
    for line in m.group(1).splitlines():
        if not line.strip():
            continue
        key, sep, val = line.partition(":")
        if not sep:
            raise AssertionError(f"{path} invalid frontmatter line: {line!r}")
        key = key.strip()
        val = val.strip()
        if val == "true":
            data[key] = True
        elif val == "false":
            data[key] = False
        elif val.startswith("[") and val.endswith("]"):
            inner = val[1:-1].strip()
            data[key] = [x.strip() for x in inner.split(",") if x.strip()] if inner else []
        else:
            data[key] = val
    return data


class AgentsConfigTest(unittest.TestCase):
    def test_all_agents_have_required_frontmatter_and_runner_is_retired(self):
        files = sorted(AGENTS_DIR.glob("*.md"))
        self.assertEqual(
            [p.name for p in files],
            ["evaluator.md", "reviewer.md", "think-context.md", "think-research.md"],
        )
        # runner.md is retired so agy executes milestones via native built-in `self` subagents.
        self.assertFalse((AGENTS_DIR / "runner.md").exists())
        # Retired skills and scripts must stay gone.
        self.assertFalse((SKILLS_DIR / "guide").exists())
        self.assertFalse((SKILLS_DIR / "tour").exists())
        self.assertFalse((PLUGIN_ROOT / "scripts" / "run_role.py").exists())
        self.assertFalse((PLUGIN_ROOT / "scripts" / "startup.py").exists())
        self.assertFalse((PLUGIN_ROOT / "scripts" / "context_budget.py").exists())
        for path in files:
            fm = parse_frontmatter(path)
            self.assertTrue(fm.get("name"), f"{path} missing name")
            self.assertTrue(fm.get("description"), f"{path} missing description")
            self.assertIs(fm.get("subagent"), True, f"{path} must set subagent: true")
            self.assertIs(fm.get("mainAgent"), False, f"{path} must set mainAgent: false")
            self.assertIsInstance(fm.get("tools"), list, f"{path} must list tools explicitly")
            self.assertIn("send_message", fm["tools"], f"{path} must include send_message")
            self.assertNotIn("model", fm, f"{path} must leave model unset so callers choose tier")

    def test_all_custom_agents_stay_read_only(self):
        eval_fm = parse_frontmatter(AGENTS_DIR / "evaluator.md")
        self.assertEqual(eval_fm["name"], "milestone-evaluator")
        self.assertIs(eval_fm.get("inheritMcp"), True)
        for name in ("evaluator.md", "reviewer.md", "think-context.md", "think-research.md"):
            fm = parse_frontmatter(AGENTS_DIR / name)
            tools = set(fm["tools"])
            self.assertTrue({"read_file", "run_command", "manage_task", "send_message"}.issubset(tools), name)
            self.assertEqual(tools & {"edit_file", "write_file", "invoke_subagent"}, set(), name)


class MilestoneRoutingTest(unittest.TestCase):
    def test_smart_and_cost_profiles_route_natively_without_run_role(self):
        text = MILESTONE_SKILL.read_text(encoding="utf-8")
        self.assertIn("`smart` profile (default", text)
        self.assertIn("model_profile.py", text)
        self.assertIn("gemini-4-neon-xhigh", text)
        self.assertIn('TypeName="self", Model="inherit"', text)
        self.assertIn("`cost` profile", text)
        self.assertRegex(text, r"pure docs, plugin text, or trivial edits.*\|.*`TypeName: \"self\"`, `Model: \"flash\"`")
        self.assertRegex(text, r"engineering work \(default:.*?\)\s*\|.*`TypeName: \"self\"`, `Model: \"pro\"`")
        self.assertRegex(text, r"really hard task.*\|.*`TypeName: \"self\"`, `Model: \"inherit\"`")
        self.assertIn("switch to cost mode", text)
        self.assertIn("switch to smart mode", text)
        for m in re.finditer(r'Model:\s*"([^"]+)"', text):
            self.assertIn(m.group(1), VALID_MODEL_TIERS)
        self.assertIn('TypeName: "milestone-reviewer"', text)
        self.assertNotIn("run_role.py", text)
        self.assertNotIn("milestone-runner-carbon", text)
        self.assertNotIn("don't fire in subagents", text.lower())
        self.assertNotIn("don't run in subagents", text.lower())
        self.assertNotIn("neither `<skills>` nor", text.lower())

    def test_think_skill_uses_native_neon_subagents_in_both_profiles(self):
        text = THINK_SKILL.read_text(encoding="utf-8")
        self.assertIn('TypeName="think-context"', text)
        self.assertIn('TypeName="think-research"', text)
        self.assertIn('Model="inherit"', text)
        self.assertIn("gemini-4-neon-xhigh", text)
        self.assertIn("smart` default and `cost", text)
        self.assertIn("model_profile.py", text)
        self.assertNotIn("run_role.py", text)
        self.assertNotIn("gemini-4-carbon-high", text)

    def test_milestone_skill_covers_worker_rules_heavy_and_hygiene(self):
        milestone = MILESTONE_SKILL.read_text(encoding="utf-8")
        self.assertIn("Worker rules", milestone)
        self.assertIn("SKILL.md", milestone)
        self.assertIn("heavy -g", milestone)
        self.assertIn("heavy -m", milestone)
        self.assertIn("400K", milestone)

    def test_playwright_mcp_rules_align_on_workspace_paths_and_http(self):
        for path in (
            PREFS_AGENTS,
            MILESTONE_SKILL,
            GATE_SKILL,
            NOTES_SKILL,
            AGENTS_DIR / "evaluator.md",
        ):
            text = path.read_text(encoding="utf-8")
            self.assertIn("http://127.0.0.1", text, f"missing http://127.0.0.1 in {path}")
            self.assertIn("file://", text, f"missing file:// ban in {path}")
            self.assertIn("brain/<id>/scratch/", text, f"missing scratch ban in {path}")
        self.assertIn(".agent/review/M<n>/", PREFS_AGENTS.read_text(encoding="utf-8"))
        self.assertIn(".playwright-mcp/", PREFS_AGENTS.read_text(encoding="utf-8"))

    def test_ui_design_routing_and_preferences_exemption(self):
        prefs = PREFS_AGENTS.read_text(encoding="utf-8")
        self.assertIn("visual UI polish", prefs)
        self.assertIn("ui_check.py", prefs)

        milestone = MILESTONE_SKILL.read_text(encoding="utf-8")
        self.assertIn("ui-design/skills/ui-design/SKILL.md", milestone)
        self.assertIn("ui-design/skills/mockup/SKILL.md", milestone)
        self.assertIn("never leave novel UI design on `hydrogen-tiered-xhigh`", milestone)
        self.assertIn("ui_check.py", milestone)

        evaluator = (AGENTS_DIR / "evaluator.md").read_text(encoding="utf-8")
        self.assertIn("ui_check.py", evaluator)

    def test_non_gate_milestone_reviewer_and_gate_evaluator_split(self):
        milestone = MILESTONE_SKILL.read_text(encoding="utf-8")
        reviewer = (AGENTS_DIR / "reviewer.md").read_text(encoding="utf-8")

        # Old "no code review" exemption on non-gate milestones is gone.
        self.assertNotIn("no code review; the next gate's review covers this milestone", milestone)
        # Non-gate milestones run milestone-reviewer on main...<commit> before squash-merge.
        self.assertIn("**Not a gate:** start `milestone-reviewer`", milestone)
        self.assertIn("`main...<commit>`", milestone)
        self.assertIn("Narrow skip rule", milestone)
        self.assertIn("excluding milestone-flow bookkeeping", milestone)
        self.assertIn("at most one non-executable prose/doc file", milestone)
        self.assertIn("`milestone-evaluator` and `REVIEW.md` remain `🚦`-gate only.", milestone)
        # Worker rules enforce milestone-reviewer on every milestone unless skipped.
        self.assertIn("Run `milestone-reviewer` (Check step 2) on every", milestone)
        # Check step 5 waits for milestone-reviewer on both gates and non-gates.
        self.assertIn("Whenever `milestone-reviewer` ran (both `🚦` gates and non-gate milestones)", milestone)
        # reviewer.md covers both non-gate and gate diffs and targeted verification.
        self.assertIn("main...<commit>", reviewer)
        self.assertIn("<base>...<commit>", reviewer)
        self.assertIn("targeted verification/repro commands", reviewer)

    def test_multislice_deep_review_wiring_and_non_gate_isolation(self):
        milestone = MILESTONE_SKILL.read_text(encoding="utf-8")
        gate = GATE_SKILL.read_text(encoding="utf-8")
        reviewer = (AGENTS_DIR / "reviewer.md").read_text(encoding="utf-8")

        # Gate Check step 2 wires deep_review_workflow.py on <base>...<commit> with model="inherit" + fallback.
        self.assertIn("scripts/deep_review_workflow.py", milestone)
        self.assertIn('"diff_range": "<base>...<commit>"', milestone)
        self.assertIn('"model": "inherit"', milestone)
        self.assertIn("**Fallback:**", milestone)
        # Explicit on-demand audit usage + zero-token CLI helper documented.
        self.assertIn("**On-demand audit:**", milestone)
        self.assertIn("scripts/deep_review.py prepare|dedupe", milestone)
        # Non-gate milestones explicitly stay strictly on single-pass milestone-reviewer.
        self.assertIn("Never run\n     `deep_review_workflow.py` or `run_workflow` on non-gate milestones.", milestone)
        self.assertIn("never `deep_review_workflow.py` on non-gates", milestone)
        # gate/SKILL.md and agents/reviewer.md align cleanly.
        self.assertIn("deep_review_workflow.py", gate)
        self.assertIn("logic_state_edge_cases", gate)
        self.assertIn("live_env_io_integration", gate)
        self.assertIn("invariants_security_verification", gate)
        self.assertIn("omitted_files", gate)
        self.assertIn("deep_review.py prepare", gate)
        self.assertIn("deep_review.py dedupe", gate)
        self.assertIn("deep_review_workflow.py", reviewer)
        self.assertTrue((PLUGIN_ROOT / "scripts" / "deep_review_workflow.py").is_file())
        self.assertTrue((PLUGIN_ROOT / "scripts" / "deep_review.py").is_file())


if __name__ == "__main__":
    unittest.main()
