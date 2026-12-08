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

import ceiling  # noqa: E402

START = datetime(2026, 11, 1, 9, 0, tzinfo=timezone.utc).timestamp()
QWEN_TOKENS, QWEN_HOURS = ceiling.CEILINGS["qwen4-max"]


def stamp(minutes: float) -> str:
    return datetime.fromtimestamp(START + minutes * 60, timezone.utc).isoformat().replace("+00:00", "Z")


# Invented entries in the shape of a runner's transcript, never a real one.
def prompt(text="Run M7.", minutes=0):
    return {"type": "user", "provenance": "real_user", "timestamp": stamp(minutes),
            "message": {"role": "user", "parts": [{"text": text}]}}


def call(minutes, request, tokens, model="qwen4-max"):
    usage = {"promptTokenCount": tokens + 10**7, "cachedContentTokenCount": 10**7,
             "candidatesTokenCount": 0, "totalTokenCount": tokens + 10**7}
    return {"type": "assistant", "timestamp": stamp(minutes), "uuid": request, "model": model,
            "message": {"role": "model", "parts": [{"text": "x"}]}, "usageMetadata": usage}


class FoldTest(unittest.TestCase):
    def test_tokens_count_once_per_request_and_leave_cache_reads_out(self):
        state = ceiling.add(ceiling.new_state(), [prompt(), call(1, "r1", 100), call(1, "r1", 100), call(2, "r2", 50)])
        self.assertEqual(sum(state["tokens"].values()), 150)

    def test_a_long_pause_counts_as_ten_minutes_of_work(self):
        state = ceiling.add(ceiling.new_state(), [prompt(), call(5, "r1", 1), call(5 + 180, "r2", 1)])
        self.assertEqual(state["work"], 5 * 60 + ceiling.GAP)

    def test_the_task_is_the_first_user_text(self):
        state = ceiling.add(ceiling.new_state(), [prompt("Run M9.\nCeiling: none"), prompt("later")])
        self.assertEqual(state["prompt"], "Run M9.\nCeiling: none")

    def test_folding_in_two_parts_gives_the_same_state(self):
        entries = [prompt(), call(3, "r1", 10), call(4, "r1", 12), call(20, "r2", 5)]
        whole = ceiling.add(ceiling.new_state(), entries)
        parts = ceiling.add(ceiling.add(ceiling.new_state(), entries[:3]), entries[3:])
        self.assertEqual(whole, parts)


class ShareTest(unittest.TestCase):
    def state(self, tokens, model="qwen4-max", minutes=1):
        return ceiling.add(ceiling.new_state(), [prompt(), call(minutes, "r1", tokens, model)])

    def test_the_larger_of_tokens_and_hours(self):
        self.assertEqual(ceiling.share(self.state(QWEN_TOKENS // 2), 1.0)["pct"], 50)
        hours = ceiling.share(self.state(1, minutes=10), 1.0)["pct"]  # 10 minutes of work
        self.assertEqual(hours, round(100 * (10 / 60) / QWEN_HOURS))

    def test_by_model(self):
        self.assertEqual(ceiling.share(self.state(QWEN_TOKENS, model="qwen4-max-2026-10"), 1.0)["pct"], 100)
        self.assertEqual(ceiling.share(self.state(QWEN_TOKENS, model="other-model"), 1.0)["pct"], 100)

    def test_a_raise_multiplies_and_none_removes_it(self):
        self.assertEqual(ceiling.share(self.state(QWEN_TOKENS), 2.0)["pct"], 50)
        self.assertIsNone(ceiling.share(self.state(QWEN_TOKENS), None))

    def test_raise_lines(self):
        self.assertEqual(ceiling.raise_factor("Run M7."), 1.0)
        self.assertIsNone(ceiling.raise_factor("Run M7.\nCeiling: none\n"))
        self.assertEqual(ceiling.raise_factor("Run M7.\n\nCeiling: 2x"), 2.0)
        self.assertEqual(ceiling.raise_factor("Run M7.", "# M7\n\nStatus: active\nCeiling: 1.5x\n"), 1.5)
        self.assertIsNone(ceiling.raise_factor("Ceiling: none", "Ceiling: 2x"))  # the task wins
        self.assertEqual(ceiling.raise_factor("the ceiling: none of it"), 1.0)  # a whole line only
        self.assertEqual(ceiling.raise_factor("Ceiling: 0x"), 1.0)  # no division by zero


class HookTest(unittest.TestCase):
    """The hook on invented transcripts: <project>/chats/<session>.jsonl and the subagents folder."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.data = root / "data"
        self.checkout = root / "checkout"
        (self.checkout / ".agent" / "milestones").mkdir(parents=True)
        self.milestone = self.checkout / ".agent" / "milestones" / "M7-thing.md"
        self.milestone.write_text("# M7 Thing\n\nStatus: active\n")
        self.main = root / "projects" / "-checkout" / "chats" / "s1.jsonl"
        self.main.parent.mkdir(parents=True)
        self.main.write_text("")
        self.transcript = root / "projects" / "-checkout" / "subagents" / "s1" / "agent-a1.jsonl"
        self.transcript.parent.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, *entries):
        with self.transcript.open("a") as f:
            for entry in entries:
                f.write(json.dumps(entry) + "\n")

    def run_hook(self, agent_type="runner", stdin=None, cwd=None):
        event = {"hook_event_name": "PostToolUse", "agent_id": "a1", "agent_type": agent_type,
                 "transcript_path": str(self.main), "cwd": str(cwd or self.checkout), "tool_name": "run_shell_command"}
        done = subprocess.run([sys.executable, "-S", str(SCRIPTS / "ceiling.py")], input=stdin or json.dumps(event),
                              capture_output=True, text=True, env=dict(os.environ, CLAUDE_PLUGIN_DATA=str(self.data)))
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)["hookSpecificOutput"]["additionalContext"] if done.stdout else None

    def test_under_the_ceiling_it_is_silent(self):
        self.write(prompt(), call(1, "r1", QWEN_TOKENS // 2))
        self.assertIsNone(self.run_hook())

    def test_past_it_the_runner_is_told_once(self):
        self.write(prompt(), call(1, "r1", QWEN_TOKENS // 2))
        self.assertIsNone(self.run_hook())
        self.write(call(2, "r2", QWEN_TOKENS // 2 + 1))  # read from where the last call stopped
        note = self.run_hook()
        self.assertIn("Status: over its ceiling", note)
        self.assertIn(f"{QWEN_TOKENS + 1:,} of {QWEN_TOKENS:,} new tokens", note)
        self.write(call(3, "r3", 10))
        self.assertIsNone(self.run_hook())

    def test_hours_of_work_count_too(self):
        minutes = int(QWEN_HOURS * 60) + 5
        self.write(prompt(), *[call(m, f"r{m}", 1) for m in range(0, minutes, 5)], call(minutes, "rl", 1))
        self.assertIn("hours of work", self.run_hook())

    def test_a_half_written_line_waits_for_the_next_call(self):
        self.write(prompt())
        with self.transcript.open("a") as f:
            f.write(json.dumps(call(1, "r1", QWEN_TOKENS))[:40])
        self.assertIsNone(self.run_hook())
        with self.transcript.open("a") as f:
            f.write(json.dumps(call(1, "r1", QWEN_TOKENS))[40:] + "\n")
        self.assertIn("over its ceiling", self.run_hook())

    def test_no_ceiling_in_the_task_or_the_milestone_file(self):
        self.write(prompt("Run M7.\nCeiling: none"), call(1, "r1", QWEN_TOKENS * 5))
        self.assertIsNone(self.run_hook())
        self.transcript.unlink()
        for state in (self.data / "ceilings").glob("*"):
            state.unlink()
        self.milestone.write_text("# M7 Thing\n\nStatus: active\nCeiling: 10x\n")
        self.write(prompt(), call(1, "r1", QWEN_TOKENS * 5))
        self.assertIsNone(self.run_hook())

    def test_the_raise_still_counts_from_a_subfolder_and_once_finish_archived_the_file(self):
        self.milestone.write_text("# M7 Thing\n\nStatus: active\nCeiling: 10x\n")
        (self.checkout / "plugins").mkdir()
        self.write(prompt(), call(1, "r1", QWEN_TOKENS * 2))
        self.assertIsNone(self.run_hook(cwd=self.checkout / "plugins"))
        (self.checkout / ".agent" / "archive").mkdir()
        self.milestone.rename(self.checkout / ".agent" / "archive" / self.milestone.name)
        self.write(call(2, "r2", 10))
        self.assertIsNone(self.run_hook())

    def test_the_milestone_is_the_one_the_task_description_names(self):
        (self.checkout / ".agent" / "milestones" / "M6-other.md").write_text("# M6 Other\n\nCeiling: none\n")
        self.transcript.with_name("agent-a1.meta.json").write_text(json.dumps({"description": "Run M7"}))
        self.write(prompt("M6 is done; now run M7."), call(1, "r1", QWEN_TOKENS * 2))
        self.assertIn("over its ceiling", self.run_hook())

    def test_a_state_file_of_another_shape_starts_over(self):
        (self.data / "ceilings").mkdir(parents=True)
        (self.data / "ceilings" / "a1.json").write_text("{}")
        self.write(prompt(), call(1, "r1", QWEN_TOKENS * 2))
        self.assertIn("over its ceiling", self.run_hook())

    def test_other_agents_and_the_main_session_are_left_alone(self):
        self.write(prompt(), call(1, "r1", QWEN_TOKENS * 5))
        self.assertIsNone(self.run_hook(agent_type="general-purpose"))
        self.assertIsNone(self.run_hook(stdin=json.dumps({"hook_event_name": "PostToolUse", "cwd": "/"})))
        self.assertFalse((self.data / "ceilings").exists())

    def test_without_an_agent_type_the_meta_file_names_the_runner(self):
        # 0.x PostToolUse events carry agent_id only; the sidecar's meta names the type
        self.transcript.with_name("agent-a1.meta.json").write_text(json.dumps({"agentType": "runner"}))
        self.write(prompt(), call(1, "r1", QWEN_TOKENS * 5))
        event = {"hook_event_name": "PostToolUse", "agent_id": "a1",
                 "transcript_path": str(self.main), "cwd": str(self.checkout), "tool_name": "run_shell_command"}
        done = subprocess.run([sys.executable, "-S", str(SCRIPTS / "ceiling.py")], input=json.dumps(event),
                              capture_output=True, text=True, env=dict(os.environ, CLAUDE_PLUGIN_DATA=str(self.data)))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("over its ceiling", done.stdout)

    def test_bad_input_fails_open(self):
        self.assertIsNone(self.run_hook(stdin='{"agent_id": "a1", "agent_type": "runner", oops'))
        self.transcript.unlink(missing_ok=True)
        self.assertIsNone(self.run_hook())


class MeasureTest(unittest.TestCase):
    def test_per_model_medians_from_invented_runners_skipping_a_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            for project, name, tokens, model in [("-a", "r1", 100, "qwen4-max"), ("-a", "r2", 300, "qwen4-max"),
                                                 ("-a", "r3", 900, "other-model"), ("-skipme", "r4", 10**9, "other-model"),
                                                 ("-a", "x5", 10**9, "other-model")]:
                folder = home / ".qwen" / "projects" / project / "subagents" / "s1"
                folder.mkdir(parents=True, exist_ok=True)
                kind = "general-purpose" if name.startswith("x") else ceiling.RUNNER
                (folder / f"agent-{name}.meta.json").write_text(json.dumps({"agentType": kind}))
                (folder / f"agent-{name}.jsonl").write_text(
                    "\n".join(json.dumps(e) for e in [prompt(), call(30, "q", tokens, model)]) + "\n")
            out = ceiling.measure(home, ["-skipme"]).splitlines()
            self.assertEqual(out[1].split()[:3], ["other-model", "1", "900"], out)
            self.assertEqual(out[2].split()[:3], ["qwen4-max", "2", "200"], out)
            self.assertIn("600 tokens, 0.5 h", out[2])  # 30 minutes apart count as 10


if __name__ == "__main__":
    unittest.main()
