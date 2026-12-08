import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import suites  # noqa: E402


def git(root, *args):
    subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                   check=True, capture_output=True)


def commit(root, name, text="x\n"):
    p = Path(root) / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    git(root, "add", "-A")
    git(root, "commit", "-qm", name)


def hook(event):
    p = subprocess.run([sys.executable, str(SCRIPTS / "runner_stop.py")], capture_output=True,
                       text=True, input=json.dumps(event))
    if not p.stdout:
        return None
    out = json.loads(p.stdout)
    return out.get("decision") or out["hookSpecificOutput"]["permissionDecision"]


class RunnerStopTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        git(self.root, "init", "-q")
        commit(self.root, "app.py")

    def tearDown(self):
        self.tmp.cleanup()

    def sub(self, status, agent="runner"):
        return {"hook_event_name": "SubagentStop", "agent_type": agent, "cwd": str(self.root),
                "last_assistant_message": f"Status: {status}\nDone.\nInbox: none"}

    def test_done_without_record_is_refused(self):
        for status in ("merged", "gate", "ready"):
            suites.git_dir(self.root).joinpath(suites.BLOCKS).unlink(missing_ok=True)
            self.assertEqual(hook(self.sub(status)), "block", status)

    def test_done_after_passing_suites_is_allowed(self):
        self.assertEqual(suites.main_in(self.root, [sys.executable, "-c", "pass"]), 0)
        self.assertIsNone(hook(self.sub("merged")))

    def test_failing_suites_record_nothing(self):
        self.assertEqual(suites.main_in(self.root, [sys.executable, "-c", "raise SystemExit(3)"]), 3)
        self.assertEqual(hook(self.sub("merged")), "block")

    def test_stopping_for_the_user_is_allowed(self):
        for status in ("waiting on you", "waiting on a job", "needs the user", "over its ceiling"):
            self.assertIsNone(hook(self.sub(status)), status)

    def test_report_without_status_is_allowed(self):
        ev = self.sub("merged")
        ev["last_assistant_message"] = "Out of budget, committed what I have."
        self.assertIsNone(hook(ev))

    def handing_back(self, status, agent="runner", tool="SubagentHandback"):
        return {"hook_event_name": "PreToolUse", "tool_name": tool, "agent_type": agent, "agent_id": "r1",
                "cwd": str(self.root), "tool_input": {"message": f"Status: {status}\nDone."}}

    def test_a_hand_back_is_denied_before_it_is_delivered(self):
        self.assertEqual(hook(self.handing_back("merged")), "deny")
        self.assertIsNone(hook(self.handing_back("waiting on you")))
        self.assertIsNone(hook(self.handing_back("merged", agent="code-review")))
        self.assertIsNone(hook(self.handing_back("merged", tool="run_shell_command")))
        self.assertEqual(suites.main_in(self.root, [sys.executable, "-c", "pass"]), 0)
        self.assertIsNone(hook(self.handing_back("merged")))

    def transcript(self, *parts):
        path = self.root / "agent-r1.jsonl"
        path.write_text("".join(json.dumps({"type": "assistant", "message": {"role": "model", "parts": [p]}}) + "\n"
                                for p in parts) + "not json\n")
        return {"hook_event_name": "SubagentStop", "agent_type": "runner", "cwd": str(self.root),
                "agent_transcript_path": str(path)}

    def test_a_stop_after_a_hand_back_is_let_go_it_was_delivered_already(self):
        call = {"functionCall": {"id": "h1", "name": "SubagentHandback", "args": {"message": "Status: merged\nDone."}}}
        self.assertIsNone(hook(self.transcript({"text": "Status: merged"}, call)))

    def test_a_stop_after_a_denied_hand_back_checks_the_text_that_followed(self):
        path = self.root / "agent-r1.jsonl"
        call = {"functionCall": {"id": "h1", "name": "SubagentHandback", "args": {"message": "Status: merged"}}}
        entries = [{"type": "assistant", "message": {"role": "model", "parts": [call]}},
                   {"type": "tool_result", "provenance": "tool_result", "message": {"role": "user", "parts": [
                       {"functionResponse": {"id": "h1", "name": "SubagentHandback",
                                             "response": {"error": "PreToolUse:SubagentHandback hook error: No record"}}}]}},
                   {"type": "assistant", "message": {"role": "model", "parts": [{"text": "Status: merged\nDone."}]}}]
        path.write_text("".join(json.dumps(e) + "\n" for e in entries))
        event = {"hook_event_name": "SubagentStop", "agent_type": "runner", "cwd": str(self.root),
                 "agent_transcript_path": str(path)}
        self.assertEqual(hook(event), "block")

    def test_a_denied_hand_back_after_a_delivered_one_leaves_the_stop_alone(self):
        path = self.root / "agent-r1.jsonl"
        def call(i, msg):
            return {"type": "assistant", "message": {"role": "model", "parts": [
                {"functionCall": {"id": i, "name": "SubagentHandback", "args": {"message": msg}}}]}}
        def result(i, error):
            return {"type": "tool_result", "provenance": "tool_result", "message": {"role": "user", "parts": [
                {"functionResponse": {"id": i, "name": "SubagentHandback",
                                      "response": {"error": "x"} if error else {"output": "x"}}}]}}
        entries = [call("h1", "Status: waiting on you"), result("h1", False), call("h2", "Status: merged"),
                   result("h2", True), {"type": "assistant", "message": {"role": "model", "parts": [{"text": "Status: merged"}]}}]
        path.write_text("".join(json.dumps(e) + "\n" for e in entries))
        event = {"hook_event_name": "SubagentStop", "agent_type": "runner", "cwd": str(self.root),
                 "agent_transcript_path": str(path)}
        self.assertIsNone(hook(event))  # h1 reached the caller already: a block now comes too late
        path.write_text("".join(json.dumps(e) + "\n" for e in entries[2:4]))
        self.assertEqual(hook(event), "block")  # the denied report, with nothing after it, is checked

    def test_a_runner_that_ended_with_text_is_read_from_its_transcript(self):
        self.assertEqual(hook(self.transcript({"text": "Status: merged\nDone."})), "block")
        self.assertIsNone(hook(self.transcript({"text": "Status: needs the user"})))

    def test_other_agents_are_not_runners(self):
        self.assertIsNone(hook(self.sub("merged", agent="code-review")))

    def test_the_users_own_session_is_never_blocked(self):
        ev = {"hook_event_name": "Stop", "cwd": str(self.root), "stop_hook_active": False,
              "last_assistant_message": "Status: merged"}
        self.assertIsNone(hook(ev))

    def test_doc_commits_keep_the_record_code_commits_drop_it(self):
        suites.record(self.root)
        commit(self.root, "ROADMAP.md")
        commit(self.root, ".agent/archive/M1-x.md")
        self.assertIsNone(hook(self.sub("merged")))
        commit(self.root, "app.py", "y = 2\n")
        self.assertEqual(hook(self.sub("merged")), "block")

    def test_an_unstaged_change_to_a_review_recording_is_a_doc(self):
        commit(self.root, ".agent/review/M1/rec.cast")
        (self.root / ".agent/review/M1/rec.cast").write_text("changed\n")  # " M path" is git's first line
        self.assertEqual(suites.dirty_code(self.root), [])
        self.assertTrue(suites.record(self.root))

    def test_uncommitted_code_blocks_and_is_not_recorded(self):
        (self.root / "app.py").write_text("changed\n")
        self.assertFalse(suites.record(self.root))
        self.assertEqual(hook(self.sub("merged")), "block")

    def test_it_lets_go_after_three_refusals(self):
        self.assertEqual([hook(self.sub("merged")) for _ in range(5)],
                         ["block", "block", "block", None, None])

    def test_the_count_is_per_runner(self):
        first = dict(self.sub("merged"), agent_id="a1")
        later = dict(self.sub("merged"), agent_id="a2")
        self.assertEqual([hook(first) for _ in range(4)], ["block", "block", "block", None])
        self.assertEqual(hook(later), "block")

    def test_suites_passed_in_a_worktree_count_after_the_merge_in_the_checkout(self):
        # a background session: the runner works in a worktree, merges in the checkout
        git(self.root, "branch", "-m", "main")
        wt = self.root / ".qwen" / "worktrees" / "m7"
        git(self.root, "worktree", "add", "-q", "-b", "feat/x", str(wt), "main")
        commit(wt, "lib.py")
        self.assertEqual(suites.main_in(wt, [sys.executable, "-c", "pass"]), 0)
        commit(wt, ".agent/archive/M7-x.md")
        git(self.root, "merge", "-q", "--ff-only", "feat/x")
        git(self.root, "worktree", "remove", str(wt))
        self.assertIsNone(hook(self.sub("merged")))


if __name__ == "__main__":
    unittest.main()
