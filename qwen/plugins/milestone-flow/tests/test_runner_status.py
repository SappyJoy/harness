import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import runner_status  # noqa: E402

NOW = datetime(2026, 10, 30, 12, 0, tzinfo=timezone.utc).timestamp()
PLAN = """# M7 🚦 Runner status

Status: active

## Plan

- [x] the reader
- [x] the tests
- [ ] the board line
      continued on a second line
- [ ] (you) look at it

## Log

- [ ] not a step
"""
PROMPT = "Run M7.\n\nLimits:\n- if `~/.cache/claude-usage/qwen` (line 2) reaches 77, stop."


def stamp(minutes_ago: float) -> str:
    when = NOW - minutes_ago * 60
    return datetime.fromtimestamp(when, timezone.utc).isoformat().replace("+00:00", "Z")


# Entries in the shape of a runner's transcript (Qwen Code 0.x): one line per part, the
# same uuid and usage repeated on each, tool results as entries of their own.
def user(minutes_ago, content, cwd="/p", **extra):
    return {"type": "user", "provenance": "real_user", "timestamp": stamp(minutes_ago), "cwd": cwd,
            "message": {"role": "user", "parts": [{"text": content}]}, **extra}


def assistant(minutes_ago, part, request="req1", out=10, cwd="/p"):
    # new tokens: (promptTokenCount - cachedContentTokenCount) + candidatesTokenCount
    usage = {"promptTokenCount": 6002, "cachedContentTokenCount": 5000, "candidatesTokenCount": out,
             "totalTokenCount": 6002 + out}
    return {
        "type": "assistant",
        "timestamp": stamp(minutes_ago),
        "uuid": "m" + request,
        "model": "qwen4-max",
        "cwd": cwd,
        "message": {"role": "model", "parts": [part]},
        "usageMetadata": usage,
    }


def tool(call_id, name, **args):
    return {"functionCall": {"id": call_id, "name": name, "args": args}}


def result(minutes_ago, call_id):
    return {"type": "tool_result", "timestamp": stamp(minutes_ago),
            "message": {"role": "user", "parts": [{"functionResponse": {"id": call_id, "name": "", "response": {"output": "ok"}}}]}}


def text(words):
    return {"text": words}


class Project:
    """A scratch home with one account, a project with a milestone file, and runners."""

    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.home = self.root / "home"
        self.project = self.root / "toolkit"
        (self.project / ".agent" / "milestones").mkdir(parents=True)
        (self.project / "ROADMAP.md").write_text("# toolkit\n")
        (self.project / ".agent" / "milestones" / "M7-runner-status.md").write_text(PLAN)
        self.account = self.home / ".qwen"
        self.folder = self.account / "projects" / "-toolkit" / "subagents" / "session1"
        self.folder.mkdir(parents=True)
        self.cache = self.root / "cache"
        (self.cache / "claude-usage").mkdir(parents=True)
        (self.cache / "claude-usage" / "qwen").write_text("17 1793349000\n64 1793451600\n")

    def runner(self, name, entries, agent="runner", description="Run M7 runner status"):
        first = user(800, PROMPT, cwd=str(self.project))
        lines = [first] + [dict(e, cwd=str(self.project)) for e in entries]
        path = self.folder / f"agent-{name}.jsonl"
        path.write_text("\n".join(json.dumps(e) for e in lines) + "\n")
        last = runner_status.epoch(lines[-1]["timestamp"])
        os.utime(path, (last, last))
        (self.folder / f"agent-{name}.meta.json").write_text(json.dumps({"agentType": agent, "description": description}))

    def status(self):
        return runner_status.collect(self.home, self.cache, NOW)


class TestRunnerStatus(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.addCleanup(self.p.tmp.cleanup)

    def only(self):
        found = self.p.status()
        self.assertEqual(len(found), 1, found)
        return found[0]

    def test_a_working_runner_shows_milestone_steps_action_age_and_tokens(self):
        self.p.runner("a", [
            assistant(5, tool("t1", "run_shell_command", command="make check"), request="r1", out=30),
            result(4, "t1"),
            assistant(3, text("Now the board."), request="r2", out=40),
            assistant(3, tool("t2", "edit", file_path="/x/scripts/board.py"), request="r2", out=40),
            assistant(3, tool("t3", "edit", file_path="/x/scripts/board.py"), request="r2", out=60),
        ])
        r = self.only()
        self.assertEqual(r["state"], "working")
        self.assertEqual((r["milestone"], r["steps_done"], r["steps_total"]), ("M7", 2, 4))
        self.assertEqual(r["label"], "M7 · 2/4 steps")
        self.assertEqual(r["action"], "edit board.py")
        self.assertEqual(r["idle"], 3 * 60)
        self.assertEqual(r["project"], "toolkit")
        # a uuid counts once, with its largest usage: r1 1032, r2 1062
        self.assertEqual(r["tokens"], (1002 + 30) + (1002 + 60))
        self.assertEqual(r["summary"], "edit board.py · 3m ago · 2k tokens · 8% of ceiling · week 64%, stop at 77%")
        self.assertEqual(r["short"], "edit board.py · 2k tokens · week 64/77%")
        self.assertRegex(r["line"], r"^toolkit +M7 · 2/4 steps +working +edit board\.py · 3m ago")
        self.assertIn("steps    2 of 4 ticked", r["detail"])
        self.assertIn("tokens   2,094 new (cache reads not counted)", r["detail"])
        self.assertIn("Runner status", r["detail"][0])
        self.assertEqual(r["detail"][-3:], ["  edit board.py", "  edit board.py", "  run_shell_command: make check"])

    def test_a_runner_asleep_on_a_command_or_a_notice_is_waiting(self):
        self.p.runner("a", [assistant(2, tool("t1", "run_shell_command", command="cd x && until grep -q done f; do sleep 5; done"))])
        self.p.runner("b", [assistant(1, text("The review runs; its notice brings me back."))])
        self.p.runner("c", [assistant(1, tool("t1", "monitor", description="watch the review"))])
        self.assertEqual([r["state"] for r in self.p.status()], ["waiting", "waiting", "waiting"])

    def test_stalled_after_ten_minutes_working_or_thirty_waiting(self):
        self.p.runner("working", [assistant(11, tool("t1", "run_shell_command", command="make check"))])
        self.p.runner("waiting_ok", [assistant(29, tool("t1", "run_shell_command", command="sleep 240"))])
        self.p.runner("waiting_stalled", [assistant(31, tool("t1", "run_shell_command", command="sleep 240"))])
        self.p.runner("fine", [assistant(9, tool("t1", "run_shell_command", command="make check"))])
        states = {Path(r["transcript"]).stem.removeprefix("agent-"): r["state"] for r in self.p.status()}
        self.assertEqual(states, {"working": "stalled", "waiting_ok": "waiting", "waiting_stalled": "stalled", "fine": "working"})
        stalled = next(r for r in self.p.status() if r["idle"] == 11 * 60)
        self.assertIn("11m ago", stalled["line"])
        self.assertIn("stalled", stalled["line"])

    def test_a_runner_that_reported_is_not_running(self):
        self.p.runner("handback", [assistant(5, tool("t1", "SubagentHandback", message="Status: merged\nM7 done."))])
        self.p.runner("plain", [assistant(5, text("Status: gate\nM7 is ready for review."))])
        self.p.runner("needs", [assistant(5, text("Status: needs the user\nWhich one?"))])
        self.p.runner("job", [assistant(5, text("Status: waiting on a job\nJob: 4242 run.out"))])
        self.p.runner("ready", [assistant(5, text("Status: ready\nM7 is ready to land."))])
        self.p.runner("over", [assistant(5, text("Status: over its ceiling\nM7: 3 of 4 steps done."))])
        self.assertEqual(self.p.status(), [])

    def test_its_share_of_the_ceiling_by_tokens_or_hours_of_work(self):
        tokens, hours = runner_status.ceiling.CEILINGS["qwen4-max"]
        # the task came 800 minutes ago: a pause counts as 10 minutes of work at most
        self.p.runner("a", [assistant(1, tool("t1", "read_file", file_path="/x/a.py"))])
        r = self.only()
        self.assertEqual(r["ceiling_pct"], round(100 * (10 / 60) / hours))
        self.assertIn(f"ceiling  {r['ceiling_pct']}%: 1k of {runner_status.thousands(tokens)} tokens, "
                      f"0.2 of {hours:g} hours of work", r["detail"])

    def test_a_raised_or_removed_ceiling(self):
        path = self.p.project / ".agent" / "milestones" / "M7-runner-status.md"
        path.write_text(PLAN.replace("Status: active", "Status: active\nCeiling: 2x"))
        self.p.runner("a", [assistant(1, tool("t1", "read_file", file_path="/x/a.py"))])
        doubled = self.only()["ceiling_pct"]
        path.write_text(PLAN.replace("Status: active", "Status: active\nCeiling: none"))
        r = self.only()
        self.assertEqual(doubled, round(100 * (10 / 60) / runner_status.ceiling.CEILINGS["qwen4-max"][1] / 2))
        self.assertIsNone(r["ceiling_pct"])
        self.assertIn("no ceiling", r["summary"])
        self.assertIn("ceiling  none for this run", r["detail"])

    def test_a_runner_the_user_interrupted_is_not_running(self):
        self.p.runner("a", [
            assistant(9, tool("t1", "run_shell_command", command="make check")),
            user(8, "[Request interrupted by user]"),
        ])
        self.assertEqual(self.p.status(), [])

    def test_a_runner_resumed_after_an_interrupt_is_running(self):
        self.p.runner("a", [
            assistant(9, tool("t1", "run_shell_command", command="make check")),
            user(8, "[Request interrupted by user]"),
            user(7, "continue"),
            assistant(1, tool("t2", "edit", file_path="/x/a.py"), request="req2"),
        ])
        self.assertEqual(self.only()["action"], "edit a.py")

    def test_a_resumed_runner_is_listed_from_the_users_next_message(self):
        self.p.runner("a", [
            assistant(9, tool("t1", "run_shell_command", command="make check")),
            user(8, "[Request interrupted by user]"),
            user(1, "continue"),
        ])
        self.assertEqual(len(self.p.status()), 1)

    def test_a_line_of_an_odd_shape_does_not_hide_the_other_runners(self):
        bad = assistant(2, tool("t1", "run_shell_command", command="ls"), request="bad")
        bad["usageMetadata"]["candidatesTokenCount"] = "n/a"
        self.p.runner("bad", [bad])
        self.p.runner("worse", [{"type": "assistant", "timestamp": stamp(1), "message": "text"}])
        self.p.runner("good", [assistant(1, tool("t1", "read_file", file_path="/x/a.py"))])
        self.assertEqual({r["id"] for r in self.p.status()}, {"bad", "worse", "good"})

    def test_a_runner_waiting_on_a_subagent_is_waiting_not_stalled(self):
        self.p.runner("a", [assistant(20, tool("t1", "agent", description="code review"))])
        self.assertEqual(self.only()["state"], "waiting")

    def test_a_runner_waiting_on_a_job_names_it_and_is_never_stalled(self):
        wait = "python3 /x/scripts/job_wait.py 4242 /tmp/trial.log"
        self.p.runner("pending", [assistant(200, tool("t1", "run_shell_command", command=wait))])
        self.p.runner("background", [
            assistant(240, tool("t1", "run_shell_command", command=wait, run_in_background=True)),
            result(240, "t1"),
            assistant(239, text("The job runs; its notice brings me back.")),
        ])
        self.p.runner("other", [assistant(240, tool("t1", "run_shell_command", command="make check"))])
        found = {r["id"]: r for r in self.p.status()}
        for name in ("pending", "background"):
            self.assertEqual(found[name]["state"], "waiting")
            self.assertEqual(found[name]["action"], "waiting on job 4242 /tmp/trial.log")
            self.assertIn("waiting on job 4242 /tmp/trial.log", found[name]["line"])
        self.assertEqual(found["other"]["state"], "stalled")  # only the job wait is exempt

    def test_the_week_is_not_shown_once_its_window_reset(self):
        (self.p.cache / "claude-usage" / "qwen").write_text("17 1793349000\n64 1793361000\n")
        self.p.runner("a", [assistant(1, tool("t1", "read_file", file_path="/x/a.py"))])
        self.assertIsNone(self.only()["week_pct"])

    def test_a_runner_that_went_on_after_its_report_is_running(self):
        self.p.runner("a", [
            assistant(9, tool("t1", "SubagentHandback", message="Status: gate\nM7.")),
            result(8, "t1"),
            user(7, "continue please"),
            assistant(1, tool("t2", "edit", file_path="/x/a.py"), request="req2"),
        ])
        self.assertEqual(self.only()["action"], "edit a.py")

    def test_runners_idle_for_half_a_day_and_other_agents_are_skipped(self):
        self.p.runner("old", [assistant(12 * 60 + 1, tool("t1", "run_shell_command", command="make"))])
        self.p.runner("review", [assistant(1, tool("t1", "run_shell_command", command="make"))], agent="code-review")
        self.assertEqual(self.p.status(), [])

    def test_without_a_milestone_file_or_a_usage_file_the_line_still_reads(self):
        (self.p.project / ".agent" / "milestones" / "M7-runner-status.md").unlink()
        (self.p.cache / "claude-usage" / "qwen").unlink()
        self.p.runner("a", [assistant(1, tool("t1", "read_file", file_path="/x/a.py"))])
        r = self.only()
        self.assertEqual((r["label"], r["steps_done"], r["week_pct"]), ("M7", None, None))
        self.assertEqual(r["summary"], "read_file a.py · 1m ago · 1k tokens · 7% of ceiling")
        self.assertIn("steps    no milestone file found", r["detail"])
        self.assertIn("budget   no current usage saved", r["detail"])

    def test_the_stop_can_be_named_as_a_seven_day_percent(self):
        self.assertEqual(runner_status.STOP[1].search("no run once seven-day 80% is hit").group(1), "80")
        self.assertIsNone(runner_status.STOP[0].search("the user reaches Qwen from the phone"))

    def test_the_command_line_prints_the_line_and_the_detail_or_json(self):
        self.p.runner("a", [assistant(1, tool("t1", "edit", file_path="/x/board.py"))])
        base = [sys.executable, str(SCRIPTS / "runner_status.py"), "--home", str(self.p.home),
                "--cache", str(self.p.cache), "--now", str(NOW)]
        text_out = subprocess.run(base, capture_output=True, text=True, check=True).stdout
        self.assertIn("working  edit board.py · 1m ago", text_out.split("\n")[0])
        self.assertIn("  recent", text_out)
        self.assertEqual(json.loads(subprocess.run(base + ["--json"], capture_output=True, text=True, check=True).stdout)[0]["state"], "working")
        empty = subprocess.run(base[:3] + [str(self.p.root / "nowhere")] + base[4:], capture_output=True, text=True, check=True)
        self.assertEqual(empty.stdout, "No runner is working.\n")


if __name__ == "__main__":
    unittest.main()
