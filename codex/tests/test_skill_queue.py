import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "plugins/milestone-flow/scripts/skill_queue.py"
SPEC = importlib.util.spec_from_file_location("skill_queue", SCRIPT)
QUEUE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(QUEUE)


def _make_fake_toolkit(base: Path, install_exit: int = 0) -> Path:
    tk = base / "codex-toolkit"
    (tk / "scripts").mkdir(parents=True)
    (tk / ".agents/plugins").mkdir(parents=True)
    (tk / "plugins/milestone-flow/.codex-plugin").mkdir(parents=True)
    (tk / "plugins/milestone-flow/skills/milestone").mkdir(parents=True)
    (tk / ".agents/plugins/marketplace.json").write_text('{"name":"harness-codex","plugins":[]}\n', encoding="utf-8")
    (tk / "plugins/milestone-flow/.codex-plugin/plugin.json").write_text('{"name":"milestone-flow"}\n', encoding="utf-8")
    (tk / "plugins/milestone-flow/skills/milestone/SKILL.md").write_text("# Milestone\n", encoding="utf-8")
    (tk / "scripts/install.sh").write_text(f"#!/bin/sh\nexit {install_exit}\n", encoding="utf-8")
    return tk


class SkillQueueTests(unittest.TestCase):
    def test_append_dedupe_list_promote_outcome_and_dismiss(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            qfile = base / "queue.jsonl"
            tk = _make_fake_toolkit(base)

            e1, created = QUEUE.append_entry(
                skill="milestone",
                kind="pitfall",
                label="measured",
                fact="Always set MISE_CEILING_PATHS when running codex in /tmp",
                check="MISE_CEILING_PATHS=$TMP codex --version < /dev/null",
                evidence="M1 probe",
                rationale="Prevents mise trust hang in isolated tests",
                signature="mise-tmp-hang",
                occurrences=2,
                repo="/tmp/demo",
                qfile=qfile,
            )
            self.assertTrue(created)
            self.assertEqual(QUEUE.pending_count(qfile), 1)

            # Deduplicates by identical (skill, fact) and by (skill, signature).
            _, created_dup = QUEUE.append_entry(
                skill="milestone",
                fact="Always set   MISE_CEILING_PATHS when running codex in /tmp",
                qfile=qfile,
            )
            self.assertFalse(created_dup)
            _, created_sig_dup = QUEUE.append_entry(
                skill="milestone",
                fact="Different wording",
                signature="mise-tmp-hang",
                qfile=qfile,
            )
            self.assertFalse(created_sig_dup)

            # Promote into toolkit file with SIM rationale + expected impact.
            promoted = QUEUE.promote_entries(
                [e1["id"]],
                into="plugins/milestone-flow/skills/milestone/SKILL.md",
                toolkit=tk,
                rationale="Eliminates isolated test timeouts",
                expected_impact="0 mise hangs in CI",
                qfile=qfile,
            )
            self.assertEqual(len(promoted), 1)
            self.assertEqual(promoted[0]["status"], "promoted")
            self.assertEqual(promoted[0]["promotion_rationale"], "Eliminates isolated test timeouts")
            self.assertEqual(promoted[0]["expected_impact"], "0 mise hangs in CI")
            target_text = (tk / "plugins/milestone-flow/skills/milestone/SKILL.md").read_text(encoding="utf-8")
            self.assertIn("## Learned facts", target_text)
            self.assertIn("MISE_CEILING_PATHS", target_text)

            # Record SIM post-promotion outcome.
            updated = QUEUE.record_outcome(
                e1["id"],
                verdict="improved",
                evidence="0 hangs across 10 isolated runs",
                qfile=qfile,
            )
            self.assertEqual(updated["outcome"]["verdict"], "improved")

            # Add second entry and dismiss it.
            e2, _ = QUEUE.append_entry(skill="fleet", fact="stale note", qfile=qfile)
            dismissed = QUEUE.dismiss_entries([e2["id"]], reason="obsolete", qfile=qfile)
            self.assertEqual(dismissed[0]["status"], "dismissed")
            self.assertEqual(QUEUE.pending_count(qfile), 0)

    def test_promote_rolls_back_on_failed_install_and_rejects_path_escape(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            qfile = base / "queue.jsonl"
            tk = _make_fake_toolkit(base, install_exit=1)
            target = tk / "plugins/milestone-flow/skills/milestone/SKILL.md"
            original = target.read_text(encoding="utf-8")

            e1, _ = QUEUE.append_entry(skill="milestone", fact="lesson one", qfile=qfile)
            with self.assertRaises(ValueError):
                QUEUE.promote_entries([e1["id"]], into="../outside.md", toolkit=tk, no_install=True, qfile=qfile)

            with self.assertRaises(subprocess.CalledProcessError):
                QUEUE.promote_entries(
                    [e1["id"]],
                    into="plugins/milestone-flow/skills/milestone/SKILL.md",
                    toolkit=tk,
                    qfile=qfile,
                )
            # File rolled back and entry still pending!
            self.assertEqual(target.read_text(encoding="utf-8"), original)
            self.assertEqual(QUEUE.pending_count(qfile), 1)

    def test_cli_round_trip(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            qfile = base / "queue.jsonl"
            tk = _make_fake_toolkit(base)

            r_app = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "append",
                    "--skill",
                    "gate",
                    "--kind",
                    "workflow",
                    "--fact",
                    "Stack reviews newest-first",
                    "--check",
                    "verify REVIEW.md header",
                    "--rationale",
                    "Keeps recent gate visible",
                    "--queue",
                    str(qfile),
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertIn("queued:", r_app.stdout)

            r_ls = subprocess.run(
                [sys.executable, str(SCRIPT), "list", "--json", "--queue", str(qfile)],
                capture_output=True,
                text=True,
                check=True,
            )
            entries = json.loads(r_ls.stdout)
            self.assertEqual(len(entries), 1)
            eid = entries[0]["id"]

            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "promote",
                    eid,
                    "--mark-only",
                    "--no-install",
                    "--toolkit",
                    str(tk),
                    "--expected-impact",
                    "cleaner reviews",
                    "--queue",
                    str(qfile),
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            r_out = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "outcome",
                    eid,
                    "--verdict",
                    "improved",
                    "--evidence",
                    "verified in M1",
                    "--queue",
                    str(qfile),
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertIn("improved", r_out.stdout)


if __name__ == "__main__":
    unittest.main()
