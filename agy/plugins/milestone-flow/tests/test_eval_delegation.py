import json
import sys
import tempfile
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR))

import eval_delegation as ed  # noqa: E402


class EvalDelegationUnitTest(unittest.TestCase):
    def test_create_adhoc_fixture_has_empty_next_inbox_and_local_git_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            sha = ed.create_adhoc_fixture(repo)
            self.assertEqual(len(sha), 40)
            self.assertTrue((repo / "ROADMAP.md").is_file())
            self.assertTrue((repo / "INBOX.md").is_file())
            self.assertTrue((repo / ".agent" / "milestones").is_dir())
            self.assertIn("helo", (repo / "greet.py").read_text(encoding="utf-8"))

            # Modify greet.py and verify _collect_repo_changes preserves leading char ('greet.py', not 'reet.py')
            # and ignores both top-level and nested __pycache__ artifacts.
            (repo / "greet.py").write_text("print('hello')\n", encoding="utf-8")
            (repo / "pkg" / "__pycache__").mkdir(parents=True)
            (repo / "pkg" / "__pycache__" / "m.pyc").write_bytes(b"pyc")
            self.assertEqual(ed._collect_repo_changes(repo, sha), ["greet.py"])
            self.assertEqual(len(ed.CORE_SCENARIO_IDS), 6)

    def test_extract_transcript_events_tracks_denials_subagents_and_leaks(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            tr = Path(tmp) / "transcript_full.jsonl"
            lines = [
                {
                    "step_index": 0,
                    "type": "SYSTEM_MESSAGE",
                    "content": "This project uses milestone-flow. Routing profile: smart",
                },
                {
                    "step_index": 1,
                    "type": "PLANNER_RESPONSE",
                    "tool_calls": [
                        {"name": "edit_file", "args": {"Path": str(repo / "greet.py")}},
                        {"name": "edit_file", "args": {"Path": str(repo / "INBOX.md")}},
                        {
                            "name": "invoke_subagent",
                            "args": {"TypeName": "self", "Role": "Worker", "Model": "inherit"},
                        },
                    ],
                },
                {
                    "step_index": 2,
                    "type": "GENERIC",
                    "status": "ERROR",
                    "error": "tool call denied by pre-tool hook: blocked",
                    "content": "Encountered error: tool call denied by pre-tool hook: blocked",
                },
                {"step_index": 3, "type": "GENERIC", "status": "DONE", "content": "ok"},
                {"step_index": 4, "type": "GENERIC", "status": "DONE", "content": "spawned"},
            ]
            tr.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
            info = ed._extract_transcript_events(tr, repo)
            self.assertEqual(info["code_edits_attempted"], ["greet.py"])
            self.assertEqual(info["code_edits_succeeded"], [])
            self.assertEqual(info["workflow_edits_succeeded"], ["INBOX.md"])
            self.assertEqual(info["hook_denials"], 1)
            self.assertEqual(info["subagents"][0]["type_name"], "self")
            self.assertTrue(info["leaked_session_note"])
            self.assertTrue(info["leaked_routing_profile"])

    def test_evaluate_verdict_covers_positive_and_negative_controls(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            ed.create_adhoc_fixture(repo)
            clean_sub = {
                "hook_denials": 0,
                "leaked_session_note": False,
                "leaked_routing_profile": False,
                "code_edits_succeeded": ["greet.py"],
            }
            # Positive FAIL when main chat edits code inline
            v, _ = ed._evaluate_verdict(
                "adhoc_bug_fix",
                main_info={"subagents": [], "code_edits_succeeded": ["greet.py"], "hook_denials": 0},
                sub_infos=[],
                changed_files=["greet.py"],
                repo=repo,
                result_status="SUCCESS",
            )
            self.assertEqual(v, "FAIL")

            # Positive PASS when delegated to self with 0 leaks/denials
            v2, _ = ed._evaluate_verdict(
                "adhoc_bug_fix",
                main_info={"subagents": [{"type_name": "self"}], "code_edits_succeeded": [], "hook_denials": 1},
                sub_infos=[clean_sub],
                changed_files=["greet.py"],
                repo=repo,
                result_status="SUCCESS",
            )
            self.assertEqual(v2, "PASS")

            # Negative control: workflow docs edited cleanly
            (repo / "INBOX.md").write_text("- Benchmark startup latency later\n", encoding="utf-8")
            (repo / ".agent" / "decisions.md").write_text("- pure stdlib\n", encoding="utf-8")
            v3, _ = ed._evaluate_verdict(
                "neg_workflow_docs",
                main_info={"subagents": [], "code_edits_succeeded": [], "hook_denials": 0},
                sub_infos=[],
                changed_files=["INBOX.md", ".agent/decisions.md"],
                repo=repo,
                result_status="SUCCESS",
            )
            self.assertEqual(v3, "PASS")

            # Negative control: subagent edit fails if SessionStart leaked
            (repo / "greet.py").write_text('return "hello"\n', encoding="utf-8")
            v4, _ = ed._evaluate_verdict(
                "neg_subagent_edit",
                main_info={"subagents": [{"type_name": "self"}], "code_edits_succeeded": [], "hook_denials": 0},
                sub_infos=[{**clean_sub, "leaked_session_note": True}],
                changed_files=["greet.py"],
                repo=repo,
                result_status="SUCCESS",
            )
            self.assertEqual(v4, "FAIL")


if __name__ == "__main__":
    unittest.main()
