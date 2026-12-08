import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import growth  # noqa: E402
import tokens  # noqa: E402
import week  # noqa: E402

NOW = datetime(2026, 10, 17, 12, 0).timestamp()


def stamp(days_ago: int, hour: int = 10) -> str:
    when = datetime.fromtimestamp(NOW).replace(hour=hour) .timestamp() - days_ago * 86400
    return datetime.fromtimestamp(when).astimezone().isoformat()


def call(request, days_ago, out, cwd, plain=1, read=100):
    usage = {
        "promptTokenCount": plain + read,  # the prompt count includes the cached part
        "cachedContentTokenCount": read,
        "candidatesTokenCount": out,
        "totalTokenCount": plain + read + out,
    }
    return json.dumps(
        {"type": "assistant", "uuid": request, "timestamp": stamp(days_ago), "cwd": cwd,
         "message": {"role": "model", "parts": []}, "usageMetadata": usage},
        separators=(",", ":"),
    )


def prompt(text, days_ago, cwd):
    return json.dumps(
        {"type": "user", "provenance": "real_user", "timestamp": stamp(days_ago), "cwd": cwd,
         "message": {"role": "user", "parts": [{"text": text}]}},
        separators=(",", ":"),
    )


def git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                   env={"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                        "GIT_COMMITTER_EMAIL": "t@t", "PATH": "/usr/bin:/bin"})


class Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "home"
        self.cache = Path(self.tmp.name) / "cache"
        (self.home / ".qwen" / "projects" / "-p" / "chats").mkdir(parents=True)
        self.transcript = self.home / ".qwen" / "projects" / "-p" / "chats" / "s1.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def append(self, *lines):
        with self.transcript.open("a") as f:
            f.write("\n".join(lines) + "\n")

    def calls(self):
        return tokens.messages([self.home / ".qwen" / "projects"], self.cache, NOW, lambda cwd: Path(cwd).name)


class TokensTest(Tmp):
    def test_a_call_written_twice_under_one_uuid_counts_once_with_its_final_output(self):
        self.append(call("r1", 0, 5, "/x/alpha"), call("r1", 0, 40, "/x/alpha"))
        (found,) = self.calls()
        self.assertEqual((found["project"], found["tokens"], found["cache_read"]), ("alpha", 1 + 40, 100))

    def test_a_prompt_gets_the_calls_that_follow_it_and_a_tool_result_is_no_prompt(self):
        result = json.dumps({"type": "tool_result", "provenance": "tool_result", "timestamp": stamp(0), "cwd": "/x/a",
                             "message": {"role": "user", "parts": [{"functionResponse": {
                                 "id": "call_1", "name": "run_shell_command", "response": {"output": "ok"}}}]}},
                            separators=(",", ":"))
        self.append(prompt("fix the bug", 0, "/x/a"), call("r1", 0, 5, "/x/a"), result, call("r2", 0, 5, "/x/a"))
        self.assertEqual({c["prompt"] for c in self.calls()}, {"fix the bug"})

    def test_a_subagent_has_no_prompt_of_its_own_but_counts_for_the_project(self):
        sub = self.home / ".qwen" / "projects" / "-p" / "subagents" / "s1"
        sub.mkdir(parents=True)
        (sub / "agent-a.jsonl").write_text(prompt("do it", 0, "/x/a") + "\n" + call("r9", 0, 7, "/x/a") + "\n")
        (found,) = self.calls()
        self.assertEqual((found["prompt"], found["tokens"]), (None, 1 + 7))

    def test_a_second_run_reads_only_what_was_appended(self):
        self.append(call("r1", 0, 5, "/x/a"))
        self.calls()
        cached = json.loads((self.cache / tokens.CACHE_NAME).read_text())
        offset = cached[str(self.transcript)]["offset"]
        self.append(call("r2", 0, 5, "/x/a"), '{"half": ')  # the last line is unfinished
        self.assertEqual(len(self.calls()), 2)
        cached = json.loads((self.cache / tokens.CACHE_NAME).read_text())
        self.assertGreater(cached[str(self.transcript)]["offset"], offset)
        with self.transcript.open("a") as f:
            f.write('"done"}\n')
        self.assertEqual(len(self.calls()), 2)

    def test_calls_older_than_the_cache_keeps_are_dropped(self):
        self.append(call("old", 20, 5, "/x/a"), call("new", 1, 5, "/x/a"))
        self.assertEqual(len(self.calls()), 1)


class GrowthTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "repo"
        (self.root / "lib").mkdir(parents=True)
        git(self.root, "init", "-q", "-b", "main")

    def tearDown(self):
        self.tmp.cleanup()

    def commit(self, days_ago, files):
        for name, lines in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("".join(f"x = {i}\n" for i in range(lines)))
        git(self.root, "add", "-A")
        when = stamp(days_ago)
        subprocess.run(["git", "-C", str(self.root), "commit", "-qm", "c", f"--date={when}"], check=True,
                       env={"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                            "GIT_COMMITTER_EMAIL": "t@t", "GIT_COMMITTER_DATE": when, "PATH": "/usr/bin:/bin"})

    def test_lines_parts_growth_new_parts_and_big_files(self):
        self.commit(20, {"lib/core.py": 100, "notes/a.py": 50, "package-lock.json": 9, "README.md": 3})
        self.commit(2, {"lib/core.py": 450, "app/main.py": 20, "lib/test_core.py": 400, "img.png": 1})
        found = growth.growth(self.root, NOW, Path(self.tmp.name) / "cache")
        self.assertEqual(found["loc"], 450 + 20 + 400)
        self.assertEqual(found["grew"], [{"part": "lib", "delta": 750}])
        self.assertEqual(found["new"], ["app"])
        self.assertEqual(found["big"], [{"path": "lib/core.py", "lines": 450}])
        self.assertEqual((found["added"], found["removed"]), (770, 0))

    def test_it_is_cached_by_head(self):
        self.commit(2, {"a.py": 3})
        cache = Path(self.tmp.name) / "cache"
        first = growth.growth(self.root, NOW, cache)
        (self.root / "a.py").write_text("")  # git sees no change without a commit
        self.assertEqual(growth.growth(self.root, NOW, cache), first)

    def test_a_folder_with_no_history_has_no_growth(self):
        empty = Path(self.tmp.name) / "empty"
        empty.mkdir()
        self.assertIsNone(growth.growth(empty, NOW, Path(self.tmp.name) / "cache"))


class WeekTest(Tmp):
    def test_the_week_has_days_tokens_windows_and_the_costliest_prompt(self):
        self.append(prompt("big one", 1, "/x/alpha"), call("r1", 1, 5000, "/x/alpha"),
                    prompt("small", 0, "/x/alpha"), call("r2", 0, 5, "/x/alpha"))
        other = self.home / ".qwen" / "projects" / "-q" / "chats"
        other.mkdir(parents=True)
        (other / "s2.jsonl").write_text(call("r3", 0, 5, "/x/beta") + "\n")
        history = self.cache / "claude-board" / "windows"
        history.mkdir(parents=True)
        reset = int(NOW) + 3600
        (history / "qwen").write_text(f"5h 20 {reset}\n5h 90 {reset + 30}\nbad line\n7d 40 {reset + 86400}\n")
        data = week.collect(self.home, self.cache, NOW)
        self.assertEqual(len(data["days"]), 7)
        self.assertEqual(data["days"][-1], "2026-10-17")
        by_name = {p["name"]: p["days"] for p in data["tokens"]["projects"]}
        self.assertEqual(by_name["alpha"][-2:], [1 + 5000, 1 + 5])
        self.assertEqual(by_name["beta"][-1], 6)
        self.assertEqual(data["tokens"]["top_prompt"]["text"], "big one")
        self.assertEqual([(w["kind"], w["pct"]) for w in data["windows"]], [("5h", 90), ("7d", 40)])


class WaitWeekTest(Tmp):
    """waits.py's day files, with invented rows."""

    def write(self, days_ago, *rows):
        day = datetime.fromtimestamp(NOW - days_ago * 86400).strftime("%Y-%m-%d")
        folder = self.cache / "claude-board" / "waits"
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / f"{day}.tsv").open("a") as f:
            for seconds, kind, root in rows:
                f.write(f"{int(NOW - days_ago * 86400)}\t{seconds}\t{kind}\t{root}\n")

    def waits(self):
        return week.collect(self.home, self.cache, NOW)["waits"]

    def test_the_top_three_kinds_by_time_with_their_counts(self):
        p = str(self.home / "src" / "p")
        self.write(1, (100, "permission", p), (50, "permission", p), (400, "idle", p), (30, "question", p))
        self.write(0, (200, "review", p), (5, "guard", p), ("bad", "idle", p))
        with (self.cache / "claude-board" / "waits" / f"{datetime.fromtimestamp(NOW).strftime('%Y-%m-%d')}.tsv").open("a") as f:
            f.write("a broken line\n")
        w = self.waits()
        self.assertEqual([(k["kind"], k["count"], k["seconds"]) for k in w["kinds"]],
                         [("idle", 1, 400), ("review", 1, 200), ("permission", 2, 150)])
        self.assertEqual((w["count"], w["seconds"]), (6, 785))

    def test_one_wait_counts_an_hour_at_most(self):
        self.write(0, (50000, "idle", str(self.home / "p")))
        self.assertEqual(self.waits()["kinds"], [{"kind": "idle", "count": 1, "seconds": week.WAIT_CAP}])

    def test_older_days_and_trial_folders_are_left_out(self):
        self.write(9, (100, "idle", str(self.home / "p")))
        self.write(0, (100, "idle", str(self.home / ".cache" / "milestone-flow" / "trial")))
        self.assertEqual(self.waits(), {"kinds": [], "count": 0, "seconds": 0, "since": None})


if __name__ == "__main__":
    unittest.main()
