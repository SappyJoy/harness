import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import waits  # noqa: E402

# Invented events and transcript lines: no real session or history line is copied here.
T0 = 1_793_000_000.0


def ev(name, session="s1", **kw):
    return {"hook_event_name": name, "session_id": session, "cwd": kw.pop("cwd", "/nowhere"), **kw}


def user(content, **kw):
    return json.dumps({"type": "user", "message": {"role": "user", "content": content}, **kw})


def result(text="ok", kind=None, error=False):
    extra = {"toolDenialKind": kind} if kind else {}
    return user([{"type": "tool_result", "tool_use_id": "t", "content": text, "is_error": bool(kind) or error}], **extra)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cache = Path(self.tmp.name) / "waits"

    def tearDown(self):
        self.tmp.cleanup()

    def feed(self, *steps):
        """(seconds after T0, event) pairs, in order."""
        for at, event in steps:
            waits.handle(event, self.cache, T0 + at)

    def rows(self):
        out = []
        for path in sorted(self.cache.glob("*.tsv")):
            for line in path.read_text().splitlines():
                start, seconds, kind, root = line.split("\t")
                out.append((kind, int(seconds)))
        return out

    def transcript(self, *lines):
        path = Path(self.tmp.name) / "t.jsonl"
        path.write_text("\n".join(lines) + "\n")
        return str(path)


class AskingTest(Base):
    def test_a_permission_waits_until_the_tool_ran(self):
        self.feed((0, ev("PermissionRequest", tool_name="Bash")), (42, ev("PostToolUse", tool_name="Bash")))
        self.assertEqual(self.rows(), [("permission", 42)])

    def test_a_question_waits_until_it_is_answered(self):
        self.feed((0, ev("PreToolUse", tool_name="AskUserQuestion")), (90, ev("PostToolUse", tool_name="AskUserQuestion")))
        self.assertEqual(self.rows(), [("question", 90)])

    def test_other_tools_open_nothing(self):
        self.feed((0, ev("PreToolUse", tool_name="Bash")), (5, ev("PostToolUse", tool_name="Bash")))
        self.assertEqual(self.rows(), [])

    def test_an_elicitation_notification_is_a_question(self):
        self.feed((0, ev("Notification", notification_type="elicitation_dialog")), (7, ev("UserPromptSubmit")))
        self.assertEqual(self.rows(), [("question", 7)])

    def test_an_idle_notification_opens_nothing(self):
        self.feed((0, ev("Notification", notification_type="idle_prompt")), (7, ev("UserPromptSubmit")))
        self.assertEqual(self.rows(), [])

    def test_a_permission_handled_at_once_is_not_a_wait(self):
        self.feed((0, ev("PermissionRequest")), (0.2, ev("PostToolUseFailure")))
        self.assertEqual(self.rows(), [])

    def test_a_subagents_tool_does_not_end_the_main_sessions_wait(self):
        self.feed(
            (0, ev("PermissionRequest")),
            (10, ev("PostToolUse", agent_id="a1")),
            (30, ev("PostToolUse")),
        )
        self.assertEqual(self.rows(), [("permission", 30)])

    def test_ask_user_questions_own_permission_request_stays_a_question(self):
        self.feed((0, ev("PreToolUse", tool_name="AskUserQuestion")),
                  (2, ev("PermissionRequest", tool_name="AskUserQuestion")),
                  (30, ev("PostToolUse", tool_name="AskUserQuestion")))
        self.assertEqual(self.rows(), [("question", 30)])

    def test_a_subagents_permission_is_its_own_wait(self):
        self.feed((0, ev("PermissionRequest", agent_id="a1")), (12, ev("PostToolUse", agent_id="a1")))
        self.assertEqual(self.rows(), [("permission", 12)])


class StopTest(Base):
    def test_a_plain_stop_is_idle_until_the_next_prompt(self):
        self.feed((0, ev("Stop", last_assistant_message="Done.")), (300, ev("UserPromptSubmit")))
        self.assertEqual(self.rows(), [("idle", 300)])

    def test_a_stop_at_a_review(self):
        self.feed((0, ev("Stop", last_assistant_message="The review is in REVIEW.md.")), (600, ev("UserPromptSubmit")))
        self.assertEqual(self.rows(), [("review", 600)])

    def test_an_auto_mode_refusal_in_the_turn(self):
        path = self.transcript(user("go"), result("denied", "automode-unavailable"))
        self.feed((0, ev("Stop", transcript_path=path)), (60, ev("UserPromptSubmit")))
        self.assertEqual(self.rows(), [("refusal", 60)])

    def test_a_refusal_before_the_last_prompt_does_not_count(self):
        path = self.transcript(user("go"), result("denied", "automode-blocked"), user("again"), result())
        self.feed((0, ev("Stop", transcript_path=path)), (60, ev("UserPromptSubmit")))
        self.assertEqual(self.rows(), [("idle", 60)])

    def test_a_guard_refusal_in_the_turn(self):
        path = self.transcript(user("go"), result("This command must target its own worktree.", error=True))
        self.feed((0, ev("Stop", transcript_path=path)), (20, ev("UserPromptSubmit")))
        self.assertEqual(self.rows(), [("guard", 20)])

    def test_a_file_read_that_quotes_the_guard_is_no_refusal(self):
        path = self.transcript(user("go"), result("GUARD = 'must target its own worktree'"))
        self.feed((0, ev("Stop", transcript_path=path)), (20, ev("UserPromptSubmit")))
        self.assertEqual(self.rows(), [("idle", 20)])

    def test_a_stop_the_session_resumes_from_alone_is_dropped(self):
        self.feed(
            (0, ev("Stop")),
            (100, ev("PostToolUse")),   # a background task woke the session
            (110, ev("Stop")),
            (200, ev("UserPromptSubmit")),
        )
        self.assertEqual(self.rows(), [("idle", 90)])

    def test_a_session_that_ends_records_nothing(self):
        self.feed((0, ev("Stop")), (5000, ev("SessionEnd")), (6000, ev("UserPromptSubmit")))
        self.assertEqual(self.rows(), [])
        self.assertEqual(list((self.cache / "open").iterdir()), [])

    def test_a_killed_sessions_wait_is_dropped_after_a_week(self):
        self.feed((0, ev("Stop", session="dead")))
        old = T0 - waits.STALE - 10
        os.utime(self.cache / "open" / "dead.main", (old, old))
        self.feed((10, ev("Stop", session="b")))
        self.assertEqual(sorted(p.name for p in (self.cache / "open").iterdir()), ["b.main"])

    def test_a_late_stop_leaves_the_next_turns_permission_wait_alone(self):
        waits.handle(ev("UserPromptSubmit"), self.cache, T0 + 1)
        waits.handle(ev("PermissionRequest"), self.cache, T0 + 2)
        waits.handle(ev("Stop"), self.cache, T0)  # started at 0, finished last
        self.feed((20, ev("PostToolUse")))
        self.assertEqual(self.rows(), [("permission", 18)])

    def test_a_late_prompt_hook_leaves_the_idle_wait_after_its_turn(self):
        waits.handle(ev("Stop"), self.cache, T0 + 3)
        waits.handle(ev("UserPromptSubmit"), self.cache, T0)  # started at 0, finished last
        self.feed((50, ev("UserPromptSubmit")))
        self.assertEqual(self.rows(), [("idle", 47)])

    def test_an_unreadable_open_file_is_removed(self):
        (self.cache / "open").mkdir(parents=True)
        (self.cache / "open" / "s1.main").write_text("garbage")
        self.feed((0, ev("PostToolUse")))
        self.assertEqual(list((self.cache / "open").iterdir()), [])

    def test_a_young_file_another_hook_is_writing_is_kept(self):
        (self.cache / "open").mkdir(parents=True)
        (self.cache / "open" / "busy.main").write_text("")
        self.feed((0, ev("Stop", session="b")))
        self.assertIn("busy.main", [p.name for p in (self.cache / "open").iterdir()])

    def test_a_stop_that_ends_after_the_users_next_prompt_opens_nothing(self):
        # the async Stop hook started at 0 and was still reading the transcript at 1, when the prompt came
        waits.handle(ev("UserPromptSubmit"), self.cache, T0 + 1)
        waits.handle(ev("Stop"), self.cache, T0)
        self.feed((100, ev("UserPromptSubmit")))
        self.assertEqual(self.rows(), [])

    def test_sessions_are_apart(self):
        self.feed((0, ev("Stop", session="a")), (10, ev("Stop", session="b")), (30, ev("UserPromptSubmit", session="a")))
        self.assertEqual(self.rows(), [("idle", 30)])


class RowTest(Base):
    def test_the_row_holds_times_kind_and_project_folder_only(self):
        root = Path(self.tmp.name) / "proj"
        (root / ".agent" / "milestones").mkdir(parents=True)
        (root / "ROADMAP.md").write_text("# p\n")
        sub = root / ".claude" / "worktrees" / "track-x" / "src"
        sub.mkdir(parents=True)
        self.feed((0, ev("PermissionRequest", cwd=str(sub), tool_input={"command": "secret words"})),
                  (3, ev("PostToolUse")))
        [line] = next(self.cache.glob("*.tsv")).read_text().splitlines()
        self.assertEqual(line.split("\t"), [f"{T0:.0f}", "3", "permission", str(root)])
        self.assertNotIn("secret", line)


class HookTest(unittest.TestCase):
    """The script as Claude Code runs it: silent, exit 0, whatever it gets."""

    def run_hook(self, stdin, cache, entrypoint="cli"):
        env = {**os.environ, "XDG_CACHE_HOME": cache, "CLAUDE_CODE_ENTRYPOINT": entrypoint}
        return subprocess.run([sys.executable, "-S", str(SCRIPTS / "waits.py")], input=stdin,
                              capture_output=True, text=True, env=env, timeout=10)

    def test_a_stop_that_mentions_post_tool_use_still_opens_its_wait(self):
        with tempfile.TemporaryDirectory() as cache:
            self.run_hook(json.dumps(ev("Stop", cwd=cache, last_assistant_message="The PostToolUse hook is done.")), cache)
            self.assertEqual(len(list(Path(cache).glob("claude-board/waits/open/s1.main"))), 1)

    def test_garbage_and_odd_events_fail_open(self):
        with tempfile.TemporaryDirectory() as cache:
            for stdin in ("", "not json", "[1]", '{"hook_event_name": "Stop", "session_id": "../x"}',
                          json.dumps(ev("Stop", transcript_path=12))):
                done = self.run_hook(stdin, cache)
                self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""), stdin)

    def test_it_records_an_interactive_session(self):
        with tempfile.TemporaryDirectory() as cache:
            self.run_hook(json.dumps(ev("PermissionRequest", cwd=cache)), cache)
            self.assertEqual(len(list(Path(cache).glob("claude-board/waits/open/s1.main"))), 1)

    def test_a_headless_run_is_left_out(self):
        with tempfile.TemporaryDirectory() as cache:
            self.run_hook(json.dumps(ev("PermissionRequest", cwd=cache)), cache, entrypoint="sdk-cli")
            self.assertEqual(list(Path(cache).iterdir()), [])

    def test_an_unwritable_cache_fails_open(self):
        with tempfile.TemporaryDirectory() as tmp:
            blocker = Path(tmp) / "file"
            blocker.write_text("")
            done = self.run_hook(json.dumps(ev("PermissionRequest")), str(blocker))
            self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""))

    def test_a_few_milliseconds_of_its_own(self):
        with tempfile.TemporaryDirectory() as cache:
            event = json.dumps(ev("PostToolUse", cwd=cache))
            started = time.perf_counter()
            for _ in range(10):
                self.run_hook(event, cache)
            per_call = (time.perf_counter() - started) / 10
            self.assertLess(per_call, 0.25)  # interpreter start included; generous for a busy machine


if __name__ == "__main__":
    unittest.main()
