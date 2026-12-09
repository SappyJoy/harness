import json
import tempfile
import unittest
from pathlib import Path

from scripts.check_package import ROOT, check
from scripts.install_preferences import MANAGED, install as install_prefs


class PackageTests(unittest.TestCase):
    def test_repository_package(self):
        self.assertEqual(check(ROOT), [])

    def test_rejects_escape_path(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / ".agents/plugins").mkdir(parents=True)
            (root / ".agents/plugins" / "marketplace.json").write_text(
                json.dumps({"name": "personal", "plugins": [
                    {"name": "outside", "source": {"path": "./../outside"}}
                ]}),
                encoding="utf-8",
            )
            self.assertTrue(any("inside the repo" in e for e in check(root)))

    def test_retired_skills_absent_and_five_agents_present(self):
        skills_dir = ROOT / "plugins/milestone-flow/skills"
        self.assertFalse((skills_dir / "guide").exists())
        self.assertFalse((skills_dir / "tour").exists())
        self.assertFalse((skills_dir / "book").exists())
        self.assertFalse((ROOT / "plugins/milestone-flow/scripts/model_profile.py").exists())

        all_skills = sorted(ROOT.glob("plugins/*/skills/*/SKILL.md"))
        self.assertEqual(len(all_skills), 12)

        agents = sorted(p.stem for p in (ROOT / "config/agents").glob("*.toml"))
        self.assertEqual(
            agents,
            [
                "milestone-evaluator",
                "milestone-reviewer",
                "milestone-runner",
                "think-context",
                "think-research",
            ],
        )

    def test_check_package_rejects_milestone_flow_post_tool_use_and_install_drift(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            plugin = root / "plugins" / "milestone-flow"
            (root / ".agents/plugins").mkdir(parents=True)
            (root / ".agents/plugins/marketplace.json").write_text(
                json.dumps(
                    {
                        "name": "harness-codex",
                        "plugins": [
                            {"name": "milestone-flow", "source": {"path": "./plugins/milestone-flow"}}
                        ],
                    }
                ),
                encoding="utf-8",
            )
            (plugin / ".codex-plugin").mkdir(parents=True)
            (plugin / ".codex-plugin/plugin.json").write_text(
                json.dumps(
                    {
                        "name": "milestone-flow",
                        "description": "test",
                        "skills": "./skills",
                        "hooks": "./hooks/hooks.json",
                    }
                ),
                encoding="utf-8",
            )
            (plugin / "skills/layout").mkdir(parents=True)
            (plugin / "skills/layout/SKILL.md").write_text(
                "---\nname: layout\ndescription: test\n---\n# Layout\n",
                encoding="utf-8",
            )
            (plugin / "hooks").mkdir(parents=True)
            (plugin / "hooks/noop.py").write_text("print('ok')\n", encoding="utf-8")
            (plugin / "hooks/hooks.json").write_text(
                json.dumps(
                    {
                        "hooks": {
                            "PostToolUse": [
                                {
                                    "hooks": [
                                        {
                                            "type": "command",
                                            "command": 'python3 "${PLUGIN_ROOT}/hooks/noop.py"',
                                        }
                                    ]
                                }
                            ],
                            "UnknownEvent": [],
                        }
                    }
                ),
                encoding="utf-8",
            )
            (root / "scripts").mkdir(parents=True)
            (root / "scripts/install.sh").write_text(
                "#!/bin/sh\nfor name in milestone-flow extra-plugin; do\n  echo $name\ndone\n",
                encoding="utf-8",
            )
            errs = check(root)
            self.assertTrue(any("PostToolUse" in e for e in errs), errs)
            self.assertTrue(any("unsupported Codex hook event UnknownEvent" in e for e in errs), errs)
            self.assertTrue(any("does not match marketplace" in e for e in errs), errs)

    def test_install_preferences_installs_all_five_agents_and_stacked_gate_prefs(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            # Pre-create an unmanaged agent file to verify it is preserved.
            (home / "agents").mkdir(parents=True)
            unmanaged = home / "agents/custom.toml"
            unmanaged.write_text('name = "custom"\n', encoding="utf-8")

            installed = install_prefs(home)
            self.assertEqual(
                installed,
                [
                    "milestone-evaluator",
                    "milestone-reviewer",
                    "milestone-runner",
                    "think-context",
                    "think-research",
                ],
            )
            for name in installed:
                body = (home / "agents" / f"{name}.toml").read_text(encoding="utf-8")
                self.assertTrue(body.startswith(MANAGED + "\n"))
            self.assertEqual(unmanaged.read_text(encoding="utf-8"), 'name = "custom"\n')

            agents_md = (home / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn("squash-merge", agents_md)
            self.assertIn("Wait-for:", agents_md)
            self.assertNotIn("check_book.py", agents_md)

    def test_milestone_flow_skills_contract_and_exclusions(self):
        milestone_md = (ROOT / "plugins/milestone-flow/skills/milestone/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("gpt-6.2-sol", milestone_md)
        self.assertIn("gpt-6.2-astra", milestone_md)
        self.assertIn("milestone-reviewer", milestone_md)
        self.assertIn("Wait-for:", milestone_md)
        self.assertIn("suites.py", milestone_md)
        self.assertIn("deep_review.py", milestone_md)
        for lens in (
            "logic_state_edge_cases",
            "live_env_io_integration",
            "invariants_security_verification",
        ):
            self.assertIn(lens, milestone_md)
        self.assertNotIn("model_profile.py", milestone_md)
        self.assertNotIn("playwright", milestone_md.lower())

        gate_md = (ROOT / "plugins/milestone-flow/skills/gate/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("# Reviews waiting", gate_md)
        self.assertIn("squash-merge", gate_md)
        self.assertIn("Wait-for:", gate_md)
        self.assertIn("deep_review.py", gate_md)
        for lens in (
            "logic_state_edge_cases",
            "live_env_io_integration",
            "invariants_security_verification",
        ):
            self.assertIn(lens, gate_md)
        self.assertNotIn("playwright", gate_md.lower())

        reviewer_toml = (ROOT / "config/agents/milestone-reviewer.toml").read_text(encoding="utf-8")
        self.assertIn("deep_review.py", reviewer_toml)
        for lens in (
            "logic_state_edge_cases",
            "live_env_io_integration",
            "invariants_security_verification",
        ):
            self.assertIn(lens, reviewer_toml)

        layout_ref = (ROOT / "plugins/milestone-flow/references/layout.md").read_text(encoding="utf-8")
        self.assertIn("Milestone sizing", layout_ref)
        self.assertIn("Wait-for:", layout_ref)
        self.assertNotIn("project.toml", layout_ref)
        self.assertNotIn("check_book.py", layout_ref)


if __name__ == "__main__":
    unittest.main()
