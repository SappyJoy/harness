import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import evaluator_stop  # noqa: E402

HEADER = "| Result line | Verdict | Command | Output |\n|---|---|---|---|\n"


def tool_use(name, **args):
    return {"type": "assistant", "message": {"role": "model",
            "parts": [{"functionCall": {"id": "call_1", "name": name, "args": args}}]}}


def table(*rows):
    return HEADER + "".join(f"| {a} | {b} | {c} | out |\n" for a, b, c in rows) + "Log claims the diff does not support: none\n"


class EvaluatorStopTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.env = dict(os.environ, CLAUDE_PLUGIN_DATA=str(self.dir / "data"))

    def tearDown(self):
        self.tmp.cleanup()

    def run_hook(self, report, calls, agent="evaluator", agent_id="e1", kind="PreToolUse"):
        """The hook's refusal as {"decision": "block", "reason"} for either event, or None. A
        PreToolUse event has the report as the hand-back's message, and only the session's
        transcript path: the evaluator's is under subagents/<session>/, as Qwen Code keeps them."""
        (self.dir / "chats").mkdir(parents=True, exist_ok=True)
        (self.dir / "chats" / "s.jsonl").write_text("")
        transcript = self.dir / "subagents" / "s" / f"agent-{agent_id}.jsonl"
        transcript.parent.mkdir(parents=True, exist_ok=True)
        transcript.write_text("".join(json.dumps(c) + "\n" for c in calls) + "not json\n")
        event = {"hook_event_name": kind, "agent_type": agent, "agent_id": agent_id,
                 "transcript_path": str(self.dir / "chats" / "s.jsonl")}
        if kind == "PreToolUse":
            event.update(tool_name="SubagentHandback", tool_input={"message": report})
        else:
            event.update(agent_transcript_path=str(transcript), last_assistant_message=report)
        p = subprocess.run([sys.executable, str(SCRIPTS / "evaluator_stop.py")], capture_output=True,
                           text=True, input=json.dumps(event), env=self.env)
        self.assertEqual(p.returncode, 0, p.stderr)
        if not p.stdout:
            return None
        out = json.loads(p.stdout)
        if kind == "PreToolUse":
            self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
            return {"decision": "block", "reason": out["hookSpecificOutput"]["permissionDecisionReason"]}
        return out

    def test_a_pass_with_a_command_that_was_not_run_is_refused_and_names_the_row(self):
        out = self.run_hook(table(("Tests pass", "pass", "`make test`"), ("Page opens", "pass", "`curl localhost:1`")),
                            [tool_use("run_shell_command", command="make test")])
        self.assertEqual(out["decision"], "block")
        self.assertIn("Page opens", out["reason"])
        self.assertNotIn("Tests pass", out["reason"])

    def test_a_pass_with_a_command_that_ran_is_let_through(self):
        report = table(("Tests pass", "pass", "`python3 -m unittest discover -s tests`"))
        self.assertIsNone(self.run_hook(report, [tool_use("run_shell_command", command="cd /w &&  python3 -m unittest discover -s tests 2>&1 | tail")]))

    def test_a_pass_with_no_command_is_refused(self):
        for n, cell in enumerate(("", "-", "n/a", "--")):
            out = self.run_hook(table(("Tests pass", "pass", cell)), [tool_use("run_shell_command", command="make --test")], agent_id=f"e{n}")
            self.assertEqual(out and out["decision"], "block", cell or "empty")

    def test_not_checked_and_fail_rows_are_let_through(self):
        report = table(("Runs on the phone", "not checked", "no device"), ("Page opens", "fail", "`curl x`"))
        self.assertIsNone(self.run_hook(report, []))

    def test_a_read_path_counts_as_evidence(self):
        report = table(("Map lists it", "pass", "Read plugins/milestone-flow/AGENTS.md"))
        self.assertIsNone(self.run_hook(report, [tool_use("read_file", file_path="/repo/plugins/milestone-flow/AGENTS.md")]))
        out = self.run_hook(report, [tool_use("read_file", file_path="/repo/README.md")], agent_id="e2")
        self.assertEqual(out["decision"], "block")

    def test_a_chain_matches_when_every_piece_ran(self):
        report = table(("x", "pass", "`make check && git diff --stat | wc -l`"))
        self.assertIsNone(self.run_hook(report, [tool_use("run_shell_command", command="make check"), tool_use("run_shell_command", command="git diff --stat main | wc -l")]))
        out = self.run_hook(report, [tool_use("run_shell_command", command="make check")], agent_id="e2")
        self.assertEqual(out["decision"], "block")

    def test_an_escaped_pipe_in_a_cell_and_a_bold_verdict(self):
        report = HEADER + "| x | **pass** | `ls \\| wc -l` | 3 |\n"
        self.assertIsNone(self.run_hook(report, [tool_use("run_shell_command", command="ls | wc -l")]))

    def test_it_lets_go_after_three_refusals_and_counts_per_evaluator(self):
        report = table(("x", "pass", "`never ran`"))
        first = [self.run_hook(report, [], agent_id="a") for _ in range(5)]
        self.assertEqual([o and o["decision"] for o in first], ["block", "block", "block", None, None])
        self.assertEqual(self.run_hook(report, [], agent_id="b")["decision"], "block")

    def test_two_evaluators_at_once_keep_their_own_count(self):
        report = table(("x", "pass", "`never ran`"))
        outs = [self.run_hook(report, [], agent_id=who) for _ in range(4) for who in ("a", "b")]
        self.assertEqual([o and o["decision"] for o in outs], ["block"] * 6 + [None, None])

    def test_a_count_it_cannot_read_or_write_lets_it_go(self):
        report = table(("x", "pass", "`never ran`"))
        (self.dir / "data").write_text("not a folder")
        self.assertIsNone(self.run_hook(report, []))

    def test_a_plain_word_does_not_match_a_read_path(self):
        report = table(("Tests pass", "pass", "`python3 -m unittest discover -s tests -p test_*.py`"))
        out = self.run_hook(report, [tool_use("grep_search", path="/repo/tests")])
        self.assertEqual(out and out["decision"], "block")

    def test_a_longer_command_or_another_target_is_not_the_one_named(self):
        for n, (cell, run) in enumerate((("make test", "make test-quick"), ("pytest", "pytest tests/test_one.py"))):
            out = self.run_hook(table(("x", "pass", f"`{cell}`")), [tool_use("run_shell_command", command=run)], agent_id=f"t{n}")
            self.assertEqual(out and out["decision"], "block", cell)
        self.assertIsNone(self.run_hook(table(("x", "pass", "`pytest`")), [tool_use("run_shell_command", command="pytest -q > out.log")], agent_id="t9"))

    def test_a_command_in_a_longer_call_still_counts(self):
        cases = (("make check", "make check\nmake test"), ("make test", "(cd x && make test)"),
                 ("make test", "make test &"), ("make test ...", "make test"),
                 ("pytest", "timeout 600 pytest -q"), ("python3 -m unittest discover", "python3 -m unittest discover -s tests"))
        for n, (cell, run) in enumerate(cases):
            self.assertIsNone(self.run_hook(table(("x", "pass", f"`{cell}`")), [tool_use("run_shell_command", command=run)], agent_id=f"k{n}"), cell)

    def test_the_named_command_must_be_the_one_run_not_a_word_in_another(self):
        cases = (("pytest", "pip install pytest"), ("pytest", "which pytest"), ("make check", "echo make check"),
                 ("pytest", "pytest -x tests/test_one.py"), ("python3 -m unittest", "python3 -m unittest -v tests.test_one"))
        for n, (cell, run) in enumerate(cases):
            out = self.run_hook(table(("x", "pass", f"`{cell}`")), [tool_use("run_shell_command", command=run)], agent_id=f"w{n}")
            self.assertEqual(out and out["decision"], "block", f"{cell} / {run}")

    def test_commands_in_backticks_with_words_between_each_count(self):
        report = table(("x", "pass", '`python3 -c "import calc;print(calc.mul(4,3))"` and `python3 -m unittest -q`'))
        calls = [tool_use("run_shell_command", command='cd /r; python3 -c "import calc;print(calc.mul(4,3))"; ls'),
                 tool_use("run_shell_command", command="cd /r; python3 -m unittest -q 2>&1|tail -5")]
        self.assertIsNone(self.run_hook(report, calls))
        out = self.run_hook(report, calls[:1], agent_id="e2")
        self.assertEqual(out and out["decision"], "block")

    def test_a_file_read_does_not_stand_in_for_a_command(self):
        report = table(("x", "pass", "`python3 -m unittest tests/test_a.py`"))
        out = self.run_hook(report, [tool_use("read_file", file_path="/repo/tests/test_a.py")])
        self.assertEqual(out and out["decision"], "block")

    def test_a_git_range_is_one_command(self):
        report = table(("x", "pass", "`git diff main...HEAD`"))
        out = self.run_hook(report, [tool_use("run_shell_command", command="git diff main"), tool_use("run_shell_command", command="echo HEAD")])
        self.assertEqual(out and out["decision"], "block")
        self.assertIsNone(self.run_hook(report, [tool_use("run_shell_command", command="git diff main...HEAD --stat")], agent_id="e2"))
        self.assertIsNone(self.run_hook(table(("x", "pass", "`git diff main…HEAD`")), [tool_use("run_shell_command", command="git diff main…HEAD")], agent_id="e3"))

    def test_a_bold_header_and_passed_are_read(self):
        report = "| Result line | **Verdict** | Commands | Output |\n|---|---|---|---|\n| x | passed | `never ran` | o |\n"
        out = self.run_hook(report, [])
        self.assertEqual(out and out["decision"], "block")

    def test_an_evaluator_that_ended_with_text_is_checked_at_its_stop(self):
        out = self.run_hook(table(("x", "pass", "`never ran`")), [tool_use("run_shell_command", command="make check")], kind="SubagentStop")
        self.assertEqual(out and out["decision"], "block")
        text = {"type": "assistant", "message": {"role": "model", "parts": [{"text": table(("x", "pass", "`never ran`"))}]}}
        out = self.run_hook("", [tool_use("run_shell_command", command="make check"), text], kind="SubagentStop", agent_id="e2")
        self.assertEqual(out and out["decision"], "block")

    def test_a_stop_after_a_hand_back_is_let_go_it_was_delivered_already(self):
        handed = {"type": "assistant", "message": {"role": "model", "parts": [{"functionCall": {
            "id": "h1", "name": "SubagentHandback", "args": {"message": table(("x", "pass", "`never ran`"))}}}]}}
        self.assertIsNone(self.run_hook("", [tool_use("run_shell_command", command="make check"), handed], kind="SubagentStop"))

    def test_another_tool_call_is_not_a_hand_back(self):
        event = {"hook_event_name": "PreToolUse", "tool_name": "run_shell_command", "agent_type": "evaluator",
                 "agent_id": "e1", "transcript_path": str(self.dir / "chats" / "s.jsonl"),
                 "tool_input": {"message": table(("x", "pass", "`never ran`"))}}
        self.run_hook("", [])
        self.assertIsNone(evaluator_stop.decide(event, self.dir / "data"))

    def test_other_agents_are_not_checked(self):
        report = table(("x", "pass", "`never ran`"))
        self.assertIsNone(self.run_hook(report, [], agent="runner"))
        self.assertIsNone(self.run_hook("placeholder", [], agent="runner"))

    def test_a_hand_back_with_no_table_is_refused_and_says_to_hand_back_the_table(self):
        for n, word in enumerate(("placeholder", "All good, nothing to table.", "")):
            out = self.run_hook(word, [], agent_id=f"n{n}")
            self.assertEqual(out and out["decision"], "block", word)
            self.assertIn("Hand back the table", out["reason"])
        out = self.run_hook("placeholder", [], kind="SubagentStop", agent_id="n9")
        self.assertEqual(out and out["decision"], "block")

    def test_a_table_with_fail_and_not_checked_rows_is_not_refused_for_its_rows(self):
        report = table(("x", "fail", "`never ran`"), ("y", "not checked", ""))
        self.assertIsNone(self.run_hook(report, []))

    def test_a_missing_table_is_refused_three_times_then_let_go(self):
        for _ in range(3):
            self.assertEqual(self.run_hook("placeholder", [])["decision"], "block")
        self.assertIsNone(self.run_hook("placeholder", []))

    def test_a_table_after_a_refusal_clears_the_count(self):
        self.assertEqual(self.run_hook("placeholder", [])["decision"], "block")
        self.assertIsNone(self.run_hook(table(("x", "pass", "`make check`")), [tool_use("run_shell_command", command="make check")]))
        self.assertFalse(list((self.dir / "data" / "evaluator-counts").glob("e1")))

    def test_a_missing_transcript_lets_it_go(self):
        event = {"hook_event_name": "SubagentStop", "agent_type": "evaluator", "agent_id": "z",
                 "agent_transcript_path": str(self.dir / "nowhere.jsonl"),
                 "last_assistant_message": table(("x", "pass", "`never ran`"))}
        self.assertIsNone(evaluator_stop.decide(event, self.dir / "data"))

    def test_a_given_path_that_is_missing_falls_back_to_the_session_folder(self):
        (self.dir / "subagents" / "s2").mkdir(parents=True)
        (self.dir / "subagents" / "s2" / "agent-e8.jsonl").write_text(json.dumps(tool_use("run_shell_command", command="make check")) + "\n")
        (self.dir / "chats").mkdir(parents=True, exist_ok=True)
        (self.dir / "chats" / "s2.jsonl").write_text("")
        event = {"hook_event_name": "SubagentStop", "agent_type": "evaluator", "agent_id": "e8",
                 "agent_transcript_path": str(self.dir / "nowhere.jsonl"), "transcript_path": str(self.dir / "chats" / "s2.jsonl"),
                 "last_assistant_message": table(("y", "pass", "`make lint`"))}
        self.assertIn("`y`", evaluator_stop.decide(event, self.dir / "data"))

    def test_the_event_without_a_transcript_path_finds_the_subagent_beside_the_session(self):
        (self.dir / "subagents" / "s1").mkdir(parents=True)
        (self.dir / "subagents" / "s1" / "agent-e9.jsonl").write_text(json.dumps(tool_use("run_shell_command", command="make check")) + "\n")
        (self.dir / "chats").mkdir(parents=True, exist_ok=True)
        (self.dir / "chats" / "s1.jsonl").write_text("")
        event = {"hook_event_name": "SubagentStop", "agent_type": "evaluator", "agent_id": "e9",
                 "transcript_path": str(self.dir / "chats" / "s1.jsonl"),
                 "last_assistant_message": table(("x", "pass", "`make check`"), ("y", "pass", "`make lint`"))}
        reason = evaluator_stop.decide(event, self.dir / "data")
        self.assertIn("`y`", reason)
        self.assertNotIn("`x`", reason)

    def test_a_planning_pass_hands_back_its_planned_checks_without_a_verdict(self):
        plan = "| Result line | Planned check | Needs |\n|---|---|---|\n| Tests pass | `make test` | nothing |\n"
        for n, task in enumerate(("Plan checks for M2 (.agent/milestones/M2-mul.md), branch feat/mul.",
                                  [{"text": "Planning pass for M2: plan checks."}])):
            self.assertIsNone(self.run_hook(plan, [task_of(task)], agent_id=f"p{n}"), task)

    def test_a_planning_pass_with_no_planned_checks_table_is_refused_with_its_own_table(self):
        for n, report in enumerate(("placeholder", "| Result line | Check |\n|---|---|\n| x | y |\n")):
            out = self.run_hook(report, [task_of("Plan checks for M2.")], agent_id=f"q{n}")
            self.assertEqual(out and out["decision"], "block", report)
            self.assertIn("Result line | Planned check | Needs", out["reason"])

    def test_a_gate_evaluator_is_not_let_off_with_a_planning_table(self):
        plan = "| Result line | Planned check | Needs |\n|---|---|---|\n| Tests pass | `make test` | nothing |\n"
        task = task_of("Evaluate M2, branch feat/mul, base abc. Run each line's planned check from ## Checks.")
        out = self.run_hook(plan, [task])
        self.assertEqual(out and out["decision"], "block")
        self.assertIn("Hand back the table", out["reason"])
        out = self.run_hook(table(("Tests pass", "pass", "`make test`")), [task], agent_id="g2")
        self.assertIn("Tests pass", out["reason"])
        out = self.run_hook(plan, [task_of("Planned checks are in ## Checks. Evaluate M2.")], agent_id="g3")
        self.assertIn("Hand back the table", out["reason"])
        out = self.run_hook(plan, [task_of("Evaluate M2: run the checks the planning pass wrote.")], agent_id="g4")
        self.assertIn("Hand back the table", out["reason"])

    def test_a_verdict_table_is_checked_as_a_gate_report_whatever_the_task(self):
        report = ("| Result line | Planned check | Verdict | Command | Output |\n|---|---|---|---|---|\n"
                  "| Tests pass | `make test` | pass | `make test` | ok |\n")
        out = self.run_hook(report, [task_of("Plan checks for M2.")])
        self.assertIn("Tests pass", out["reason"])
        self.assertIsNone(self.run_hook(report, [task_of("Plan checks for M2."), tool_use("run_shell_command", command="make test")],
                                        agent_id="v2"))

    def test_a_stop_with_no_text_yet_is_let_go_its_hand_back_was_delivered(self):
        self.assertIsNone(self.run_hook("", [], kind="SubagentStop"))
        self.assertIsNone(self.run_hook("", [task_of("Plan checks for M2.")], kind="SubagentStop", agent_id="s2"))

    def test_a_pass_in_a_table_with_no_command_column_is_refused(self):
        out = self.run_hook("| Result line | Verdict | Evidence |\n|---|---|---|\n| Tests pass | pass | looked |\n", [])
        self.assertIn("Tests pass", out["reason"])

    def test_a_planning_task_with_words_before_it_is_still_the_planning_pass(self):
        plan = "| Result line | Planned check | Needs |\n|---|---|---|\n| Tests pass | `make test` | nothing |\n"
        self.assertIsNone(self.run_hook(plan, [task_of("M86 gate Start: Plan checks for M86.")]))

    def test_a_first_line_of_another_shape_is_no_task_and_no_crash(self):
        weird = [{"type": "user", "message": "Plan checks"}, {"type": "user", "message": {"parts": "Plan checks"}}, ["x"]]
        out = self.run_hook("placeholder", weird)
        self.assertIn("Hand back the table", out["reason"])

    def test_a_table_without_pass_rows_after_a_refusal_clears_the_count(self):
        self.assertEqual(self.run_hook("placeholder", [])["decision"], "block")
        self.assertTrue(list((self.dir / "data" / "evaluator-counts").glob("e1")))
        self.assertIsNone(self.run_hook(table(("x", "fail", "`make check`")), []))
        self.assertFalse(list((self.dir / "data" / "evaluator-counts").glob("e1")))


def task_of(content):
    """The first line of a subagent's transcript: the task its caller gave it."""
    parts = [{"text": content}] if isinstance(content, str) else content
    return {"type": "user", "provenance": "real_user", "message": {"role": "user", "parts": parts}}


if __name__ == "__main__":
    unittest.main()
