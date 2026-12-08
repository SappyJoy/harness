import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import refusals  # noqa: E402

# Invented lines in the shape of a transcript: no real session is copied here.
def prompt(text="go on"):
    return {"type": "user", "provenance": "real_user", "timestamp": "2026-11-03T10:00:00Z",
            "message": {"role": "user", "parts": [{"text": text}]}}


def result(kind=None, text="ok", error=False, stamp="2026-11-03T10:01:00Z"):
    response = {"error": text} if error else {"output": text}
    entry = {
        "type": "tool_result",
        "provenance": "tool_result",
        "timestamp": stamp,
        "message": {"role": "user", "parts": [{"functionResponse": {"id": "t", "name": "run_shell_command", "response": response}}]},
    }
    if kind:
        entry["toolDenialKind"] = kind  # a legacy field classify still honors
    return entry


def turn(*entries):
    return [json.dumps(e) for e in entries]


class ClassifyTest(unittest.TestCase):
    def test_no_verdict_and_unparsed_are_refused(self):
        self.assertEqual(refusals.classify(result("automode-unavailable", "x", True)), "refused")
        self.assertEqual(refusals.classify(result("automode-parsing-error", "x", True)), "refused")

    def test_the_safety_safeguard_text_is_refused(self):
        text = "The auto mode classifier request refused by the safety safeguard"
        self.assertEqual(refusals.classify(result(None, text, True)), "refused")

    def test_a_judged_call_is_blocked_not_refused(self):
        self.assertEqual(refusals.classify(result("automode-blocked", "judged", True)), "blocked")

    def test_approved_plain_and_user_denied_calls_are_neither(self):
        for entry in (result(), result("user-rejected", "no", True), result("permission-rule", "no", True)):
            self.assertIsNone(refusals.classify(entry))

    def test_a_file_that_mentions_the_safeguard_is_not_a_refusal(self):
        self.assertIsNone(refusals.classify(result(None, "notes: " + "x" * 500 + refusals.SAFEGUARD)))


class TurnTest(unittest.TestCase):
    def test_counts_the_last_turn_only(self):
        found = refusals.last_turn(turn(
            prompt(), result("automode-unavailable", "x", True), prompt("again"),
            result("automode-unavailable", "x", True), result("automode-blocked", "j", True), result()))
        self.assertEqual((found["refused"], found["blocked"], found["run"]), (1, 1, 0))

    def test_ten_in_a_row_stopped_it(self):
        found = refusals.last_turn(turn(prompt(), *[result("automode-unavailable", "x", True)] * 10))
        self.assertTrue(found["stopped"])
        self.assertEqual(found["last"], "2026-11-03T10:01:00Z")

    def test_a_pass_between_breaks_the_run(self):
        entries = [result("automode-unavailable", "x", True)] * 6 + [result()] + [result("automode-unavailable", "x", True)] * 6
        found = refusals.last_turn(turn(prompt(), *entries))
        self.assertEqual((found["refused"], found["stopped"]), (12, False))

    def test_a_task_notice_does_not_start_a_turn(self):
        found = refusals.last_turn(turn(prompt(), result("automode-unavailable", "x", True), prompt("<task-notification>done")))
        self.assertEqual(found["refused"], 1)

    def test_a_slash_command_starts_a_turn_and_an_interrupt_does_not(self):
        entries = [prompt(), result("automode-unavailable", "x", True), prompt("[Request interrupted by user]")]
        self.assertEqual(refusals.last_turn(turn(*entries))["refused"], 1)
        entries.append(prompt("<command-message>go</command-message>"))
        self.assertEqual(refusals.last_turn(turn(*entries))["refused"], 0)

    def test_garbage_lines_are_skipped(self):
        self.assertEqual(refusals.last_turn(["{", "[]", "null"])["refused"], 0)

    def test_read_of_a_missing_file_is_empty(self):
        self.assertEqual(refusals.read(Path("/nonexistent/x.jsonl"))["refused"], 0)

    def test_read_a_file_tail(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "s.jsonl"
            path.write_text("\n".join(turn(prompt(), result("automode-unavailable", "x", True))) + "\n")
            self.assertEqual(refusals.read(path)["refused"], 1)


if __name__ == "__main__":
    unittest.main()
