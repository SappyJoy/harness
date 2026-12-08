import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

MF_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = MF_ROOT / "scripts" / "skill_queue.py"
INBOX_WATCH = MF_ROOT / "scripts" / "inbox_watch.py"
WRAP_SKILL = MF_ROOT / "skills" / "wrap" / "SKILL.md"

sys.path.insert(0, str(SCRIPT.parent))
import inbox_watch as iw  # noqa: E402
import skill_queue as sq  # noqa: E402


def run_queue(*args, cwd=None, env=None):
    merged_env = {**os.environ, **(env or {})}
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=cwd,
        env=merged_env,
        capture_output=True,
        text=True,
    )


class SkillQueueTest(unittest.TestCase):
    def test_queue_path_precedence(self):
        with tempfile.TemporaryDirectory() as d:
            old_q = os.environ.pop("AGY_SKILL_QUEUE", None)
            old_xdg = os.environ.pop("XDG_STATE_HOME", None)
            try:
                os.environ["XDG_STATE_HOME"] = f"{d}/xdg"
                self.assertEqual(sq.queue_path(), Path(f"{d}/xdg/agy-toolkit/skill-queue.jsonl"))
                os.environ["AGY_SKILL_QUEUE"] = f"{d}/env-q.jsonl"
                self.assertEqual(sq.queue_path(), Path(f"{d}/env-q.jsonl"))
                self.assertEqual(sq.queue_path(f"{d}/cli-q.jsonl"), Path(f"{d}/cli-q.jsonl"))
            finally:
                if old_q is not None:
                    os.environ["AGY_SKILL_QUEUE"] = old_q
                else:
                    os.environ.pop("AGY_SKILL_QUEUE", None)
                if old_xdg is not None:
                    os.environ["XDG_STATE_HOME"] = old_xdg
                else:
                    os.environ.pop("XDG_STATE_HOME", None)

    def test_append_list_dedup_from_external_repo_and_promote_into_temp_toolkit(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            ext_repo = base / "other-project"
            ext_repo.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=ext_repo, check=True)

            qfile = base / "state" / "queue.jsonl"
            env = {"AGY_SKILL_QUEUE": str(qfile)}

            # Append from external repo without touching toolkit.
            r1 = run_queue(
                "append",
                "--skill",
                "fleet",
                "--label",
                "measured",
                "--fact",
                "dev-board exposes 42 sensors on bus 0",
                "--evidence",
                "data/on-device-inventory.md",
                cwd=ext_repo,
                env=env,
            )
            self.assertEqual(r1.returncode, 0, r1.stderr)
            self.assertIn("queued:", r1.stdout)

            # Duplicate pending fact does not duplicate entry.
            r_dup = run_queue(
                "append",
                "--skill",
                "fleet",
                "--fact",
                "dev-board   exposes 42 sensors on bus 0",
                cwd=ext_repo,
                env=env,
            )
            self.assertEqual(r_dup.returncode, 0, r_dup.stderr)
            self.assertIn("already queued:", r_dup.stdout)

            listed = run_queue("list", "--json", cwd=ext_repo, env=env)
            self.assertEqual(listed.returncode, 0, listed.stderr)
            rows = json.loads(listed.stdout)
            self.assertEqual(len(rows), 1)
            entry_id = rows[0]["id"]
            self.assertEqual(rows[0]["status"], "pending")
            self.assertEqual(rows[0]["repo"], str(ext_repo))

            # Promote from outside agy/toolkit without --toolkit must refuse.
            bad_pro = run_queue("promote", entry_id, "--into", "x.md", "--no-install", cwd=ext_repo, env=env)
            self.assertNotEqual(bad_pro.returncode, 0)
            self.assertIn("not inside agy/toolkit", bad_pro.stderr)

            # Create a throwaway toolkit root and promote into it with --no-install.
            fake_toolkit = base / "fake-toolkit"
            rel_target = "plugins/fleet/references/measured.md"
            target_file = fake_toolkit / rel_target
            target_file.parent.mkdir(parents=True)
            target_file.write_text("# Measured\n", encoding="utf-8")

            # Reject path traversal outside toolkit root.
            esc = run_queue(
                "promote",
                entry_id,
                "--toolkit",
                str(fake_toolkit),
                "--into",
                "../escape.md",
                "--no-install",
                env=env,
            )
            self.assertNotEqual(esc.returncode, 0)

            pro = run_queue(
                "promote",
                entry_id,
                "--toolkit",
                str(fake_toolkit),
                "--into",
                rel_target,
                "--no-install",
                "--queue",
                str(qfile),
            )
            self.assertEqual(pro.returncode, 0, pro.stderr)
            self.assertIn(f"promoted: {entry_id} -> {rel_target}", pro.stdout)

            doc = target_file.read_text(encoding="utf-8")
            self.assertIn("## Learned facts", doc)
            self.assertIn("dev-board exposes 42 sensors on bus 0", doc)
            self.assertIn("(other-project)", doc)
            self.assertIn("data/on-device-inventory.md", doc)

            pending_after = json.loads(run_queue("list", "--status", "pending", "--json", env=env).stdout)
            self.assertEqual(pending_after, [])
            promoted_after = json.loads(run_queue("list", "--status", "promoted", "--json", env=env).stdout)
            self.assertEqual(len(promoted_after), 1)
            self.assertEqual(promoted_after[0]["promoted_to"], rel_target)

    def test_promote_runs_install_script_when_enabled_and_dismiss_works(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            qfile = base / "q.jsonl"
            env = {"AGY_SKILL_QUEUE": str(qfile)}

            fake_toolkit = base / "toolkit"
            (fake_toolkit / "plugins" / "milestone-flow").mkdir(parents=True)
            (fake_toolkit / "plugins" / "milestone-flow" / "plugin.json").write_text("{}")
            (fake_toolkit / "plugins" / "fleet").mkdir(parents=True)
            (fake_toolkit / "plugins" / "fleet" / "plugin.json").write_text("{}")
            marker = base / "installed.flag"
            install_sh = fake_toolkit / "scripts" / "install.sh"
            install_sh.parent.mkdir(parents=True)
            install_sh.write_text(f"#!/bin/sh\ntouch {str(marker)!r}\n", encoding="utf-8")
            install_sh.chmod(install_sh.stat().st_mode | stat.S_IXUSR)

            r_a = run_queue("append", "--skill", "fleet", "--fact", "Fact one", env=env)
            r_b = run_queue("append", "--skill", "fleet", "--fact", "Fact two", env=env)
            self.assertEqual(r_a.returncode, 0)
            self.assertEqual(r_b.returncode, 0)
            rows = json.loads(run_queue("list", "--json", env=env).stdout)
            id1, id2 = rows[0]["id"], rows[1]["id"]

            # Promote id1 inside fake_toolkit without --no-install; verifies scripts/install.sh runs.
            pro = run_queue("promote", id1, "--mark-only", cwd=fake_toolkit, env=env)
            self.assertEqual(pro.returncode, 0, pro.stderr)
            self.assertTrue(marker.is_file())

            dis = run_queue("dismiss", id2, "--reason", "superseded", env=env)
            self.assertEqual(dis.returncode, 0, dis.stderr)
            dismissed = json.loads(run_queue("list", "--status", "dismissed", "--json", env=env).stdout)
            self.assertEqual(len(dismissed), 1)
            self.assertEqual(dismissed[0]["note"], "superseded")
            self.assertIn("dismissed_at", dismissed[0])

            # Already promoted entries cannot be dismissed or promoted twice.
            self.assertNotEqual(run_queue("dismiss", id1, env=env).returncode, 0)
            self.assertNotEqual(run_queue("promote", id1, "--mark-only", cwd=fake_toolkit, env=env).returncode, 0)

    def test_promote_rolls_back_on_install_failure_and_rejects_dir_or_duplicate_ids(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            qfile = base / "q.jsonl"
            env = {"AGY_SKILL_QUEUE": str(qfile)}

            fake_toolkit = base / "toolkit"
            (fake_toolkit / "plugins/fleet").mkdir(parents=True)
            target_md = fake_toolkit / "plugins/fleet/notes.md"
            target_md.write_text("# Original\n", encoding="utf-8")
            install_sh = fake_toolkit / "scripts" / "install.sh"
            install_sh.parent.mkdir(parents=True)
            install_sh.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            install_sh.chmod(install_sh.stat().st_mode | stat.S_IXUSR)

            self.assertEqual(run_queue("append", "--skill", "fleet", "--fact", "Rollback check", env=env).returncode, 0)
            entry_id = json.loads(run_queue("list", "--json", env=env).stdout)[0]["id"]

            # Directory targets and duplicate IDs must fail cleanly.
            bad_dir = run_queue("promote", entry_id, "--toolkit", str(fake_toolkit), "--into", "plugins/fleet", "--no-install", env=env)
            self.assertNotEqual(bad_dir.returncode, 0)
            self.assertIn("file inside toolkit root", bad_dir.stderr)
            bad_dup = run_queue("promote", entry_id, entry_id, "--toolkit", str(fake_toolkit), "--mark-only", "--no-install", env=env)
            self.assertNotEqual(bad_dup.returncode, 0)

            # Failing install.sh must restore target file and keep entry pending.
            failed_install = run_queue("promote", entry_id, "--toolkit", str(fake_toolkit), "--into", "plugins/fleet/notes.md", env=env)
            self.assertNotEqual(failed_install.returncode, 0)
            self.assertEqual(target_md.read_text(encoding="utf-8"), "# Original\n")
            still_pending = json.loads(run_queue("list", "--status", "pending", "--json", env=env).stdout)
            self.assertEqual(len(still_pending), 1)
            self.assertEqual(still_pending[0]["id"], entry_id)

    def test_inbox_watch_only_reports_queue_inside_toolkit_repo(self):
        from unittest import mock

        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            qfile = base / "queue.jsonl"
            env_patch = {
                "AGY_SKILL_QUEUE": str(qfile),
                "MILESTONE_FLOW_SUBAGENT_ROLE": "",
                "MILESTONE_FLOW_CONVERSATION_DB": str(base / "nonexistent.db"),
            }
            with mock.patch.dict(os.environ, env_patch):
                sq.append_entry(skill="fleet", fact="SSH timeout note", qfile=qfile)

                # Non-toolkit milestone-flow project sees zero overhead.
                normal = base / "normal"
                (normal / ".agent" / "milestones").mkdir(parents=True)
                (normal / "ROADMAP.md").write_text("# P\n")
                out_normal = iw.on_session_start(
                    {"hookEventName": "SessionStart", "conversationId": "c1", "cwd": str(normal)},
                    normal,
                    base / "data1",
                )
                msg_normal = out_normal["injectSteps"][0]["systemMessage"]["systemMessage"]
                self.assertNotIn("Skill learning queue", msg_normal)

                # Toolkit repo sees pending count reminder.
                tk = base / "toolkit"
                (tk / ".agent" / "milestones").mkdir(parents=True)
                (tk / "ROADMAP.md").write_text("# T\n")
                (tk / "plugins" / "milestone-flow").mkdir(parents=True)
                (tk / "plugins" / "milestone-flow" / "plugin.json").write_text("{}")
                (tk / "plugins" / "fleet").mkdir(parents=True)
                (tk / "plugins" / "fleet" / "plugin.json").write_text("{}")
                out_tk = iw.on_session_start(
                    {"hookEventName": "SessionStart", "conversationId": "c2", "cwd": str(tk)},
                    tk,
                    base / "data2",
                )
                msg_tk = out_tk["injectSteps"][0]["systemMessage"]["systemMessage"]
                self.assertIn("Skill learning queue has 1 pending item(s)", msg_tk)

    def test_wrap_skill_mentions_skill_queue(self):
        text = WRAP_SKILL.read_text(encoding="utf-8")
        self.assertIn("skill_queue.py", text)
        self.assertIn("--kind", text)
        self.assertIn("--check", text)
        self.assertIn("never edit `agy/toolkit` branches", text)

    def test_milestone_skill_mentions_generalized_skill_queue(self):
        milestone_text = (MF_ROOT / "skills" / "milestone" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("skill_queue.py append", milestone_text)
        self.assertIn("--kind", milestone_text)
        self.assertIn("--check", milestone_text)
        self.assertIn("Never edit `agy/toolkit` branches from another repo", milestone_text)

    def test_generalized_pitfall_kind_and_check_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            ext_repo = base / "other-app"
            ext_repo.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=ext_repo, check=True)
            qfile = base / "queue.jsonl"
            env = {"AGY_SKILL_QUEUE": str(qfile)}

            # Append a general coding/verification pitfall with concrete check.
            r1 = run_queue(
                "append",
                "--skill",
                "preferences",
                "--kind",
                "pitfall",
                "--label",
                "measured",
                "--fact",
                "Playwright checks against live SSE dashboards hang without a hard timeout",
                "--check",
                "Wrap live-server Playwright probes in `timeout 60s` and pass domcontentloaded",
                "--evidence",
                "demo-app M5 task-12",
                cwd=ext_repo,
                env=env,
            )
            self.assertEqual(r1.returncode, 0, r1.stderr)
            self.assertIn("queued:", r1.stdout)

            # Append a legacy-style fact entry to confirm kind filtering and backwards compatibility.
            r2 = run_queue(
                "append",
                "--skill",
                "fleet",
                "--fact",
                "arm-host needs headless OpenCV wheel",
                cwd=ext_repo,
                env=env,
            )
            self.assertEqual(r2.returncode, 0, r2.stderr)

            # Filter by --kind pitfall returns only the pitfall entry with its check field.
            pitfalls = json.loads(run_queue("list", "--kind", "pitfall", "--json", env=env).stdout)
            self.assertEqual(len(pitfalls), 1)
            self.assertEqual(pitfalls[0]["skill"], "preferences")
            self.assertEqual(pitfalls[0]["kind"], "pitfall")
            self.assertIn("timeout 60s", pitfalls[0]["check"])
            entry_id = pitfalls[0]["id"]

            # Human-readable list shows kind tag and check line.
            pretty = run_queue("list", "--kind", "pitfall", env=env).stdout
            self.assertIn("[pitfall, measured]", pretty)
            self.assertIn("check: Wrap live-server Playwright probes", pretty)

            # Promotion stays strictly gated to agy/toolkit.
            bad = run_queue("promote", entry_id, "--into", "plugins/preferences/rules/AGENTS.md", "--no-install", cwd=ext_repo, env=env)
            self.assertNotEqual(bad.returncode, 0)
            self.assertIn("not inside agy/toolkit", bad.stderr)

            # Promote into throwaway toolkit writes kind + bold Check section.
            fake_toolkit = base / "toolkit"
            rel = "plugins/preferences/rules/AGENTS.md"
            target = fake_toolkit / rel
            target.parent.mkdir(parents=True)
            target.write_text("# Preferences\n", encoding="utf-8")
            pro = run_queue(
                "promote",
                entry_id,
                "--toolkit",
                str(fake_toolkit),
                "--into",
                rel,
                "--no-install",
                env=env,
            )
            self.assertEqual(pro.returncode, 0, pro.stderr)
            doc = target.read_text(encoding="utf-8")
            self.assertIn("[pitfall, measured]", doc)
            self.assertIn("— **Check:** Wrap live-server Playwright probes", doc)
            self.assertIn("*(evidence: demo-app M5 task-12)*", doc)

            # Invalid --kind rejected.
            bad_kind = run_queue("append", "--skill", "preferences", "--kind", "bogus", "--fact", "x", env=env)
            self.assertNotEqual(bad_kind.returncode, 0)

    def test_promote_refuses_non_toolkit_plugin_repo(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            other_repo = base / "other-plugin-repo"
            (other_repo / "scripts").mkdir(parents=True)
            (other_repo / "scripts" / "install.sh").write_text("#!/bin/sh\n", encoding="utf-8")
            (other_repo / "plugins" / "ui-design").mkdir(parents=True)
            (other_repo / "plugins" / "ui-design" / "plugin.json").write_text("{}", encoding="utf-8")
            qfile = base / "q.jsonl"
            env = {"AGY_SKILL_QUEUE": str(qfile)}

            self.assertEqual(run_queue("append", "--skill", "preferences", "--fact", "Gate check", env=env).returncode, 0)
            entry_id = json.loads(run_queue("list", "--json", env=env).stdout)[0]["id"]

            res = run_queue("promote", entry_id, "--mark-only", "--no-install", cwd=other_repo, env=env)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("not inside agy/toolkit", res.stderr)

    def test_sim_rationale_signature_dedup_and_outcome_lifecycle(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            qfile = base / "q.jsonl"
            env = {"AGY_SKILL_QUEUE": str(qfile)}

            # Append trace-mined candidate with SIM rationale + signature + occurrences.
            r1 = run_queue(
                "append",
                "--skill",
                "preferences",
                "--kind",
                "pitfall",
                "--source",
                "trace_miner",
                "--signature",
                "edit_file_miss:stale_target",
                "--occurrences",
                "4",
                "--fact",
                "Re-read target lines before edit_file on modified files",
                "--check",
                "Run bounded read_file before edit_file",
                "--rationale",
                "4 trajectories hit stale-target edit misses wasting turns",
                "--evidence",
                "app:a1b2(3 misses)",
                env=env,
            )
            self.assertEqual(r1.returncode, 0, r1.stderr)
            self.assertIn("queued:", r1.stdout)

            # Same (skill, signature) deduplicates even with slightly reworded fact.
            r_dup = run_queue(
                "append",
                "--skill",
                "preferences",
                "--kind",
                "pitfall",
                "--source",
                "trace_miner",
                "--signature",
                "edit_file_miss:stale_target",
                "--fact",
                "Different wording for same failure signature",
                env=env,
            )
            self.assertEqual(r_dup.returncode, 0, r_dup.stderr)
            self.assertIn("already queued:", r_dup.stdout)

            rows = json.loads(run_queue("list", "--json", env=env).stdout)
            self.assertEqual(len(rows), 1)
            entry_id = rows[0]["id"]
            self.assertEqual(rows[0]["source"], "trace_miner")
            self.assertEqual(rows[0]["occurrences"], 4)
            self.assertEqual(rows[0]["signature"], "edit_file_miss:stale_target")

            # Cannot record outcome before promotion.
            bad_out = run_queue("outcome", entry_id, "--verdict", "improved", env=env)
            self.assertNotEqual(bad_out.returncode, 0)
            self.assertIn("must be promoted", bad_out.stderr)

            # Promote into throwaway toolkit with expected impact; preserves rationale.
            fake_toolkit = base / "toolkit"
            rel = "plugins/preferences/rules/AGENTS.md"
            target = fake_toolkit / rel
            target.parent.mkdir(parents=True)
            target.write_text("# Preferences\n", encoding="utf-8")
            pro = run_queue(
                "promote",
                entry_id,
                "--toolkit",
                str(fake_toolkit),
                "--into",
                rel,
                "--no-install",
                "--expected-impact",
                "Cut edit_file misses by >=50%",
                env=env,
            )
            self.assertEqual(pro.returncode, 0, pro.stderr)

            # Record post-promotion SIM outcome.
            oc = run_queue(
                "outcome",
                entry_id,
                "--verdict",
                "improved",
                "--evidence",
                "telemetry.py: edit misses dropped 86 -> 12",
                "--note",
                "verified over 7d",
                env=env,
            )
            self.assertEqual(oc.returncode, 0, oc.stderr)
            self.assertIn("outcome:", oc.stdout)

            promoted = json.loads(run_queue("list", "--status", "promoted", "--json", env=env).stdout)
            self.assertEqual(promoted[0]["promotion_rationale"], "4 trajectories hit stale-target edit misses wasting turns")
            self.assertEqual(promoted[0]["expected_impact"], "Cut edit_file misses by >=50%")
            self.assertEqual(promoted[0]["outcome"]["verdict"], "improved")
            self.assertIn("86 -> 12", promoted[0]["outcome"]["evidence"])

            pretty = run_queue("list", "--status", "promoted", env=env).stdout
            self.assertIn("rationale:", pretty)
            self.assertIn("expected_impact:", pretty)
            self.assertIn("outcome: improved", pretty)

            # Dismissed signature also prevents re-queuing (anti-bloat regularization).
            r2 = run_queue(
                "append",
                "--skill",
                "milestone",
                "--signature",
                "truncation_sink:pytest",
                "--fact",
                "Redirect verbose pytest output",
                env=env,
            )
            self.assertIn("queued:", r2.stdout)
            id2 = json.loads(run_queue("list", "--status", "pending", "--json", env=env).stdout)[0]["id"]
            self.assertEqual(run_queue("dismiss", id2, "--reason", "noisy", env=env).returncode, 0)
            r2_again = run_queue(
                "append",
                "--skill",
                "milestone",
                "--signature",
                "truncation_sink:pytest",
                "--fact",
                "Redirect verbose pytest output",
                env=env,
            )
            self.assertIn("already queued:", r2_again.stdout)
            self.assertEqual(json.loads(run_queue("list", "--status", "pending", "--json", env=env).stdout), [])


if __name__ == "__main__":
    unittest.main()
