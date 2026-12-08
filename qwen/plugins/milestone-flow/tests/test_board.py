import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "board.py"
sys.path.insert(0, str(SCRIPT.parent))

import board  # noqa: E402
import machine_lock  # noqa: E402

NOW = 1_800_000_000


class Fake(unittest.TestCase):
    """A fake home: one account (~/.qwen), a milestone-flow project, a plain repo, a scratch one."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "home"
        self.default = self.home / ".qwen"
        self.personal = self.default  # 0.x has one account; the old fixtures' second name points here
        self.default.mkdir(parents=True)
        self.alpha = self.project("src/alpha")
        self.plain = self.home / "src" / "plain"
        (self.plain / ".git").mkdir(parents=True)
        self.agents_file = Path(self.tmp.name) / "agents.json"
        self.lock = Path(self.tmp.name) / "lock"  # never the real lock or GPU
        env = mock.patch.dict(os.environ, {"HEAVY_LOCK_DIR": str(self.lock), "HEAVY_NVIDIA_SMI": "/nonexistent"})
        env.start()
        self.addCleanup(env.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def project(self, where, base=None):
        root = (base or self.home) / where
        (root / ".agent" / "milestones").mkdir(parents=True)
        (root / ".agent" / "archive" / "M2-review").mkdir(parents=True)
        (root / ".agent" / "archive" / "M1-first.md").write_text("# M1 First\n\nStatus: done\n")
        (root / ".agent" / "archive" / "M2-second.md").write_text(
            "# M2 🚦 Second\n\nStatus: done\n"
        )
        (root / ".agent" / "milestones" / "M3-third.md").write_text(
            "# M3 🚦 Third\n\nStatus: active\n"
        )
        (root / ".agent" / "milestones" / "M4-fourth.md").write_text(
            "# M4 Fourth\n\nStatus: planned\n"
        )
        (root / "ROADMAP.md").write_text(
            "# Alpha\n\n## Now\n\nM3.\n\n## Waiting on you\n\n"
            "- [ ] Review M3 — in REVIEW.md; Qwen waits for it\n"
            "- [ ] Log in to npm: `npm login` — M4 needs it; Qwen waits for it\n"
            "- [ ] Look at the notes — Qwen doesn't wait\n"
            "- [x] Done already\n\n## Next\n\n- [ ] M4 Fourth\n"
        )
        return root

    def write_agents(self, **by_account):
        self.agents_file.write_text(json.dumps(by_account))

    def collect(self, **by_account):
        self.write_agents(**by_account)
        fake = json.loads(self.agents_file.read_text())
        return board.collect(self.home, self.home / ".cache", fake, NOW)

    def transcript(self, config, cwd, session="s1", lines=()):
        folder = config / "projects" / ("-" + str(cwd).strip("/").replace("/", "-")) / "chats"
        folder.mkdir(parents=True, exist_ok=True)
        head = [{"type": "system", "subtype": "session_source"},
                {"type": "user", "provenance": "real_user", "cwd": str(cwd),
                 "message": {"role": "user", "parts": [{"text": "hi"}]}}]
        (folder / f"{session}.jsonl").write_text(
            "\n".join(json.dumps(x) for x in [*head, *lines]) + "\n"
        )


class UsageTest(Fake):
    def read(self, text):
        folder = self.home / ".cache" / "claude-usage"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "qwen-personal").write_text(text)
        return board.usage(self.home / ".cache", "qwen-personal")

    def test_both_windows(self):
        got = self.read("42 1800003600\n71 1800400000\n")
        self.assertEqual(got["five_hour"], {"pct": 42, "resets_at": 1800003600})
        self.assertEqual(got["seven_day"], {"pct": 71, "resets_at": 1800400000})

    def test_a_file_from_before_the_seven_day_window(self):
        got = self.read("42 1800003600\n")
        self.assertEqual(got["five_hour"]["pct"], 42)
        self.assertIsNone(got["seven_day"])

    def test_garbage_is_no_window(self):
        self.assertEqual(self.read("x y\n"), {"five_hour": None, "seven_day": None})

    def test_no_file(self):
        self.assertEqual(
            board.usage(self.home / ".cache", "qwen"), {"five_hour": None, "seven_day": None}
        )

    def test_accounts_are_named_for_the_user(self):
        data = self.collect()
        self.assertEqual(
            [(a["key"], a["label"]) for a in data["accounts"]],
            [("qwen", "qwen")],
        )


class SessionTest(Fake):
    def agent(self, **fields):
        return {
            "pid": 10,
            "cwd": str(self.alpha),
            "kind": "interactive",
            "startedAt": 1_000_000,
            "sessionId": "sid-1",
            **fields,
        }

    def only(self, agent, account="qwen"):
        return self.collect(**{account: [agent]})["sessions"][0]

    def test_a_session_asking_for_permission_needs_an_answer(self):
        got = self.only(self.agent(status="waiting", waitingFor="permission prompt", name="mesh"))
        self.assertEqual(
            (got["activity"], got["detail"], got["name"]), ("answer", "permission prompt", "mesh")
        )

    def test_a_background_session_says_what_it_needs(self):
        job = self.personal / "jobs" / "ab12cd34"
        job.mkdir(parents=True)
        (job / "state.json").write_text(
            json.dumps({"needs": "approve Bash: pnpm build", "detail": "building"})
        )
        got = self.only(
            self.agent(kind="background", id="ab12cd34", status="waiting", state="blocked")
        )
        self.assertEqual((got["activity"], got["detail"]), ("answer", "approve Bash: pnpm build"))

    def test_a_blocked_background_session_without_a_need_is_idle(self):
        got = self.only(
            self.agent(kind="background", id="ab12cd34", status="idle", state="blocked")
        )
        self.assertEqual(got["activity"], "idle")

    def test_a_blocked_background_session_with_a_need_waits_for_the_user(self):
        job = self.default / "jobs" / "ee"
        job.mkdir(parents=True)
        (job / "state.json").write_text(
            json.dumps(
                {"needs": "login required", "name": "Old idea", "updatedAt": "2027-01-15T08:00:00Z"}
            )
        )
        got = self.only(
            self.agent(kind="background", id="ee", state="blocked", pid=None), account="qwen"
        )
        self.assertEqual(
            (got["activity"], got["detail"], got["name"]), ("answer", "login required", "Old idea")
        )
        self.assertEqual(got["since"], 1_800_000_000.0)

    def test_busy_is_working_and_done_is_idle(self):
        self.assertEqual(self.only(self.agent(status="busy"))["activity"], "working")
        self.assertEqual(
            self.only(self.agent(status="idle", kind="background", id="x", state="done"))[
                "activity"
            ],
            "idle",
        )

    def test_since_and_tmux_come_from_the_live_session_file(self):
        (self.personal / "sessions").mkdir()
        (self.personal / "sessions" / "10.json").write_text(
            json.dumps({"statusUpdatedAt": 1_799_990_000_000, "tmux": "0:@3.%7"})
        )
        got = self.only(self.agent(status="busy"))
        self.assertEqual((got["since"], got["tmux"]), (1_799_990_000.0, "0:@3.%7"))

    def test_since_falls_back_to_the_start(self):
        self.assertEqual(self.only(self.agent(status="busy"))["since"], 1000.0)

    def test_the_project_is_the_one_the_folder_is_in(self):
        (self.alpha / "src" / "deep").mkdir(parents=True)
        got = self.only(self.agent(cwd=str(self.alpha / "src" / "deep")))
        self.assertEqual((got["project"], got["project_path"]), ("alpha", str(self.alpha)))

    def test_a_plain_repo_is_a_project_name_only(self):
        data = self.collect(**{"qwen": [self.agent(cwd=str(self.plain / "sub"))]})
        self.assertEqual(data["sessions"][0]["project"], "plain")
        self.assertNotIn("plain", [p["name"] for p in data["projects"]])

    def test_a_session_without_an_id_is_ignored(self):
        data = self.collect(**{"qwen": [{"pid": 1, "cwd": "/x", "kind": "interactive"}]})
        self.assertEqual(data["sessions"], [])


class ProjectTest(Fake):
    def row(self):
        self.transcript(self.personal, self.alpha)
        return next(p for p in self.collect()["projects"] if p["name"] == "alpha")

    def test_milestones_done_of_all(self):
        got = self.row()
        self.assertEqual((got["done"], got["total"]), (2, 4))

    def test_the_current_milestone_is_the_active_one(self):
        got = self.row()["current"]
        self.assertEqual(
            (got["id"], got["title"], got["gate"], got["status"]), ("M3", "Third", True, "active")
        )

    def test_without_an_active_one_the_review_then_the_next(self):
        (self.alpha / ".agent" / "milestones" / "M3-third.md").write_text(
            "# M3 🚦 Third\n\nStatus: review\n"
        )
        self.assertEqual(self.row()["current"]["status"], "review")
        (self.alpha / ".agent" / "milestones" / "M3-third.md").unlink()
        self.assertEqual(self.row()["current"]["id"], "M4")

    def test_waiting_on_you_lines_with_their_line_numbers(self):
        got = self.row()["waiting"]
        self.assertEqual([w["line"] for w in got], [9, 10, 11])
        self.assertEqual([w["blocks"] for w in got], [True, True, False])

    def test_a_review_line_is_left_out_when_review_md_lists_it(self):
        (self.alpha / "REVIEW.md").write_text("# Review: M3 🚦 Third\n\n## Try it\n")
        got = self.row()
        self.assertEqual(len(got["reviews"]), 1)
        self.assertEqual([w["line"] for w in got["waiting"]], [10, 11])

    def test_reviews_open_and_put_off(self):
        (self.alpha / "REVIEW.md").write_text(
            "# Review: M5 🚦 Newer\n\n## Try it\n\n# Review: M4 Older\n\nPut off 2027-01-01: Qwen went on.\n"
        )
        got = self.row()["reviews"]
        self.assertEqual(
            [(r["milestone"], r["title"], r["line"], r["put_off"]) for r in got],
            [("M5", "Newer", 1, False), ("M4", "Older", 5, True)],
        )

    def test_a_review_written_in_a_worktree_shows_with_its_path(self):
        # a background session writes its gate's review in its own worktree
        wt = self.alpha / ".qwen" / "worktrees" / "m5"
        wt.mkdir(parents=True)
        (wt / "REVIEW.md").write_text("# Review: M5 🚦 Newer\n")
        got = self.row()["reviews"]
        self.assertEqual([(r["milestone"], r["path"]) for r in got], [("M5", str(wt / "REVIEW.md"))])

    def test_a_worktree_that_copied_the_checkouts_review_adds_no_row(self):
        (self.alpha / "REVIEW.md").write_text("# Review: M3 🚦 Third\n")
        wt = self.alpha / ".qwen" / "worktrees" / "track-x"
        wt.mkdir(parents=True)
        (wt / "REVIEW.md").write_text("# Review: M3 🚦 Third\n")
        got = self.row()["reviews"]
        self.assertEqual([r["path"] for r in got], [str(self.alpha / "REVIEW.md")])

    def test_a_worktree_copy_of_a_review_the_checkout_archived_adds_no_row(self):
        (self.alpha / ".agent" / "archive").mkdir(parents=True, exist_ok=True)
        (self.alpha / ".agent" / "archive" / "M3-third.md").write_text("# M3 🚦 Third\n")
        wt = self.alpha / ".qwen" / "worktrees" / "ahead-M5"
        wt.mkdir(parents=True)
        (wt / "REVIEW.md").write_text("# Review: M3 🚦 Third\n\n# Review: M5 🚦 Fifth\n")
        self.assertEqual([r["milestone"] for r in self.row()["reviews"]], ["M5"])

    def test_projects_come_from_transcripts_not_from_scratch_folders(self):
        scratch = self.project("jobs/x/tmp/proj", base=self.personal)
        elsewhere = self.project("tmp/proj", base=self.home / ".cache")
        self.transcript(self.personal, scratch, session="s2")
        self.transcript(self.personal, elsewhere, session="s3")
        self.transcript(self.personal, self.alpha)
        self.assertEqual([p["name"] for p in self.collect()["projects"]], ["alpha"])

    def test_a_folder_without_the_method_is_no_project(self):
        self.transcript(self.personal, self.plain)
        self.assertEqual(self.collect()["projects"], [])

    def test_a_transcript_whose_first_lines_have_no_cwd(self):
        folder = self.personal / "projects" / "-x" / "chats"
        folder.mkdir(parents=True)
        (folder / "s.jsonl").write_text(
            '{"type":"system"}\n' + json.dumps({"cwd": str(self.alpha)}) + "\n"
        )
        self.assertEqual([p["name"] for p in self.collect()["projects"]], ["alpha"])


class NeedsTest(Fake):
    def test_ordered_by_the_action_they_need_with_counts(self):
        (self.alpha / "REVIEW.md").write_text("# Review: M3 🚦 Third\n")
        agents = [
            {
                "pid": 1,
                "cwd": str(self.alpha),
                "kind": "interactive",
                "startedAt": 1_000,
                "sessionId": "a",
                "name": "newer",
                "status": "waiting",
                "waitingFor": "permission prompt",
            },
            {
                "pid": 2,
                "cwd": str(self.alpha),
                "kind": "interactive",
                "startedAt": 500,
                "sessionId": "b",
                "name": "older",
                "status": "waiting",
                "waitingFor": "permission prompt",
            },
            {
                "pid": 3,
                "cwd": str(self.alpha),
                "kind": "interactive",
                "startedAt": 500,
                "sessionId": "c",
                "name": "busy",
                "status": "busy",
            },
            {
                "pid": 4,
                "cwd": str(self.plain),
                "kind": "interactive",
                "startedAt": 500,
                "sessionId": "d",
                "name": "rest",
                "status": "idle",
            },
        ]
        data = self.collect(**{"qwen": agents})
        self.assertEqual(
            [(n["kind"], n["title"]) for n in data["needs"]][:3],
            [("answer", "older"), ("answer", "newer"), ("review", "M3 Third")],
        )
        self.assertEqual([n["kind"] for n in data["needs"]][3:], ["waiting", "waiting"])
        self.assertEqual(
            data["counts"], {"answer": 2, "review": 1, "track": 0, "ready": 0, "waiting": 2, "refused": 0, "working": 1, "sessions": 4, "runners": 0}
        )

    def test_a_review_row_says_whether_it_is_put_off(self):
        self.transcript(self.personal, self.alpha)
        (self.alpha / "REVIEW.md").write_text(
            "# Review: M5 🚦 Newer\n\n# Review: M4 Older\n\nPut off 2027-01-01: Qwen went on.\n"
        )
        rows = [n for n in self.collect()["needs"] if n["kind"] == "review"]
        self.assertEqual([(r["title"], r["put_off"]) for r in rows], [("M5 Newer", False), ("M4 Older", True)])

    def test_a_waiting_row_knows_its_file_and_line(self):
        self.transcript(self.personal, self.alpha)
        rows = self.collect()["needs"]
        self.assertEqual(
            (rows[0]["path"], rows[0]["line"], rows[0]["detail"]),
            (f"{self.alpha}/ROADMAP.md", 9, "Qwen waits for it"),
        )

    def test_every_row_knows_its_project(self):
        (self.alpha / "REVIEW.md").write_text("# Review: M3 🚦 Third\n")
        agent = {
            "pid": 1,
            "cwd": str(self.alpha),
            "kind": "interactive",
            "startedAt": 1,
            "sessionId": "a",
        }
        rows = self.collect(**{"qwen": [{**agent, "status": "waiting"}]})["needs"]
        self.assertEqual({r["project_path"] for r in rows}, {str(self.alpha)})
        self.assertEqual([r["kind"] for r in rows], ["answer", "review", "waiting", "waiting"])

    def test_nothing_waits(self):
        data = self.collect()
        self.assertEqual((data["needs"], data["sessions"], data["projects"]), ([], [], []))
        self.assertEqual(data["counts"]["sessions"], 0)


class TrackTest(Fake):
    def track(self, slug, report=True):
        worktree = self.alpha / ".qwen" / "worktrees" / f"track-{slug}"
        worktree.mkdir(parents=True)
        (worktree / "ROADMAP.md").write_text("# Alpha copy\n")  # a worktree holds the files
        (worktree / ".agent" / "milestones").mkdir(parents=True)
        if report:
            (worktree / "TRACK.md").write_text("# Track\n")
        return worktree

    def agent(self, worktree, **fields):
        return {"pid": 10, "cwd": str(worktree), "kind": "background", "startedAt": 1_000_000,
                "sessionId": "sid-t", **fields}

    def test_a_track_session_belongs_to_its_project(self):
        worktree = self.track("scorer", report=False)
        data = self.collect(**{"qwen": [self.agent(worktree, status="busy")]})
        self.assertEqual(data["sessions"][0]["project"], "alpha")
        self.assertNotIn("track-scorer", [p["name"] for p in data["projects"]])

    def test_a_finished_track_needs_the_user_and_opens_its_report(self):
        worktree = self.track("scorer")
        self.transcript(self.personal, worktree)  # how the board knows the project
        rows = [r for r in self.collect()["needs"] if r["kind"] == "track"]
        self.assertEqual(
            [(r["project"], r["title"], r["path"]) for r in rows],
            [("alpha", "track scorer", str(worktree / "TRACK.md"))],
        )

    def test_a_track_still_working_does_not_need_the_user(self):
        worktree = self.track("scorer")
        data = self.collect(**{"qwen": [self.agent(worktree, status="busy")]})
        self.assertEqual([r for r in data["needs"] if r["kind"] == "track"], [])

    def test_a_track_without_a_report_yet_is_no_row(self):
        self.transcript(self.personal, self.track("scorer", report=False))
        self.assertEqual(self.collect()["counts"]["track"], 0)


class ReadyTest(Fake):
    def git(self, cwd, *args):
        subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                       check=True, capture_output=True)

    def handed_off(self, name, *trailers):
        """alpha as a git repo with a worktree whose branch's last commit has the trailers."""
        if not (self.alpha / ".git").exists():
            self.git(self.alpha, "init", "-q", "-b", "main")
            self.git(self.alpha, "add", ".")
            self.git(self.alpha, "commit", "-qm", "init")
        wt = self.alpha / ".qwen" / "worktrees" / name
        self.git(self.alpha, "worktree", "add", "-q", "-b", f"feat/{name}", str(wt), "main")
        self.git(wt, "commit", "-q", "--allow-empty", "-m", "docs(roadmap): M4 done",
                 *[a for t in trailers for a in ("--trailer", t)])
        self.transcript(self.personal, self.alpha)  # how the board knows the project
        return wt

    def test_a_handed_off_branch_needs_the_user_with_its_worktree(self):
        wt = self.handed_off("m4", "Ready-to-land: M4")
        self.handed_off("m5")  # no trailer: still the session's
        data = self.collect()
        rows = [r for r in data["needs"] if r["kind"] == "ready"]
        self.assertEqual([(r["title"], r["path"], r["branch"], r["detail"]) for r in rows],
                         [("M4 ready to land", str(wt), "feat/m4", "docs(roadmap): M4 done")])
        self.assertEqual(data["counts"]["ready"], 1)


class RunnerTest(Fake):
    def test_a_running_runner_is_in_the_data_with_its_line_and_the_count(self):
        folder = self.personal / "projects" / "-alpha" / "subagents" / "sess"
        folder.mkdir(parents=True)
        when = datetime.fromtimestamp(NOW - 120, timezone.utc).isoformat().replace("+00:00", "Z")
        call = {"functionCall": {"id": "t1", "name": "edit", "args": {"file_path": "/x/a.py"}}}
        lines = [
            {"type": "user", "provenance": "real_user", "timestamp": when, "cwd": str(self.alpha),
             "message": {"role": "user", "parts": [{"text": "Run M3."}]}},
            {"type": "assistant", "timestamp": when, "cwd": str(self.alpha), "uuid": "r", "model": "qwen4-max",
             "message": {"role": "model", "parts": [call]},
             "usageMetadata": {"promptTokenCount": 0, "cachedContentTokenCount": 0,
                               "candidatesTokenCount": 5, "totalTokenCount": 5}},
        ]
        (folder / "agent-a1.jsonl").write_text("\n".join(json.dumps(x) for x in lines))
        (folder / "agent-a1.meta.json").write_text(json.dumps({"agentType": "runner"}))
        os.utime(folder / "agent-a1.jsonl", (NOW - 120, NOW - 120))
        data = self.collect()
        self.assertEqual(data["counts"]["runners"], 1)
        row = data["runners"][0]
        self.assertEqual((row["project"], row["milestone"], row["state"], row["action"]), ("alpha", "M3", "working", "edit a.py"))
        self.assertEqual(self.collect(**{})["runners"][0]["idle"], 120)


class MachineTest(Fake):
    def test_the_lock_is_in_the_data(self):
        (self.lock / "leases").mkdir(parents=True)
        start = machine_lock.stat_fields(os.getpid())[19]
        (self.lock / "leases" / "1-x").write_text(
            f"pid={os.getpid()}\nstart={start}\nstate=held\ngpu=1\nram_mb=300\nproject=alpha\n"
            "session=abcd1234\nsince=5\ncmd=train.py\n")
        machine = self.collect()["machine"]
        self.assertEqual([(r["project"], r["cmd"], r["gpu"]) for r in machine["leases"]], [("alpha", "train.py", True)])
        self.assertEqual(machine["ram"]["held_mb"], 300)

    def test_no_lock_is_an_empty_section(self):
        self.assertEqual(self.collect()["machine"]["leases"], [])


class TailTest(Fake):
    def test_entries_with_fields_of_the_wrong_type(self):
        lines = [
            {"type": "assistant", "message": "just text"},
            {"type": "assistant", "message": {"parts": [{"text": 5}]}},
            {"type": "assistant", "message": {"parts": [{"functionCall": {"name": None, "args": "ls"}}]}},
            {"type": "user", "provenance": "real_user", "message": {"parts": [{"text": "last"}]}},
        ]
        self.transcript(self.personal, self.alpha, session="abc", lines=lines)
        self.assertEqual(board.tail(self.home, "abc"), "you: hi\n\nqwen: [None]\n\nyou: last")

    def test_a_transcript_that_goes_away_before_it_is_opened(self):
        folder = self.personal / "projects" / "-x" / "chats"
        folder.mkdir(parents=True)
        (folder / "abc.jsonl").symlink_to(self.personal / "gone.jsonl")
        self.assertEqual(board.tail(self.home, "abc"), "")

    def test_the_last_messages_as_text(self):
        lines = [
            {
                "type": "assistant",
                "message": {
                    "parts": [
                        {"text": "Reading the file."},
                        {"functionCall": {"name": "run_shell_command", "args": {"command": "pnpm build"}}},
                    ]
                },
            },
            {"type": "tool_result",
             "message": {"parts": [{"functionResponse": {"id": "c1", "name": "run_shell_command",
                                                         "response": {"output": "ok"}}}]}},
            {"type": "user", "provenance": "system",
             "message": {"parts": [{"text": "injected context"}]}},
            {"type": "user", "provenance": "real_user", "message": {"parts": [{"text": "thanks   a lot"}]}},
        ]
        self.transcript(self.personal, self.alpha, session="abc", lines=lines)
        got = board.tail(self.home, "abc")
        self.assertEqual(
            got, "you: hi\n\nqwen: Reading the file. [run_shell_command] pnpm build\n\nqwen: ok\n\nyou: thanks a lot"
        )

    def test_only_the_last_few(self):
        lines = [{"type": "user", "provenance": "real_user", "message": {"parts": [{"text": f"m{i}"}]}} for i in range(30)]
        self.transcript(self.personal, self.alpha, session="abc", lines=lines)
        got = board.tail(self.home, "abc").split("\n\n")
        self.assertEqual((len(got), got[-1]), (board.TAIL_MESSAGES, "you: m29"))

    def test_unknown_session(self):
        self.assertEqual(board.tail(self.home, "nope"), "")


class RobustTest(Fake):
    """Files that Qwen, the user or a crash left in a bad state: the board shows
    what it can and never stops."""

    def agent(self, **fields):
        return {
            "pid": 10,
            "cwd": str(self.alpha),
            "kind": "background",
            "startedAt": 1_000_000,
            "sessionId": "sid-1",
            "id": "ab12cd34",
            **fields,
        }

    def sessions(self, agent=None):
        return self.collect(**{"qwen": [agent or self.agent()]})["sessions"]

    def job(self, content):
        folder = self.personal / "jobs" / "ab12cd34"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "state.json").write_bytes(content)

    def test_a_job_file_that_is_not_an_object(self):
        for content in (b"[1]", b'"x"', b"3", b"null", b"\xe9", b'{"needs": '):
            self.job(content)
            self.assertEqual(self.sessions()[0]["activity"], "idle", content)

    def test_fields_of_the_wrong_type(self):
        self.job(json.dumps({"needs": {"a": 1}, "detail": [1], "name": 5}).encode())
        (self.personal / "sessions").mkdir()
        (self.personal / "sessions" / "10.json").write_text(json.dumps({"statusUpdatedAt": "x"}))
        got = self.sessions(self.agent(state="blocked", name=["x"], startedAt="y"))[0]
        self.assertEqual(
            (got["activity"], got["detail"], got["name"], got["since"]),
            ("idle", "", "ab12cd34", 0.0),
        )

    def test_a_session_without_a_kind(self):
        agent = self.agent()
        del agent["kind"]
        self.assertEqual(self.sessions(agent)[0]["kind"], "")

    def test_things_that_are_not_sessions(self):
        got = self.sessions(None)
        self.assertEqual(len(got), 1)
        data = self.collect(**{"qwen": ["x", 3, None, {"sessionId": 5, "cwd": "/x"}]})
        self.assertEqual(data["sessions"], [])

    def test_bytes_that_are_not_utf8(self):
        (self.alpha / "ROADMAP.md").write_bytes(b"# A\n\n## Waiting on you\n\n- [ ] caf\xe9\n")
        (self.alpha / "REVIEW.md").write_bytes(b"# Review: M3 Third \xe9\n")
        (self.alpha / ".agent" / "milestones" / "M4-fourth.md").write_bytes(b"# M4 \xe9\n")
        (self.home / ".cache" / "claude-usage").mkdir(parents=True)
        (self.home / ".cache" / "claude-usage" / "qwen-personal").write_bytes(b"4\xe9 5\n")
        self.transcript(self.personal, self.alpha)
        data = self.collect()
        project = data["projects"][0]
        self.assertEqual([r["milestone"] for r in project["reviews"]], ["M3"])
        self.assertEqual([w["text"] for w in project["waiting"]], ["caf\ufffd"])
        self.assertEqual(project["total"], 4)
        self.assertEqual(data["accounts"][0]["five_hour"], None)

    def test_numbers_that_do_not_fit_or_are_not_numbers(self):
        huge = json.loads("1" + "0" * 400)
        for value in (huge, float("nan"), float("inf"), True):
            self.assertEqual(board.as_number(value), 0.0, value)
        self.assertEqual(board.as_number(3), 3.0)

    def test_json_nested_too_deep_is_no_data(self):
        path = self.personal / "deep.json"
        path.write_text("[" * 1_000_000 + "]" * 1_000_000)
        self.assertIsNone(board.read_json(path))

    def test_a_tmux_field_that_is_not_text(self):
        for value in (5, {"a": 1}, ["x"], ""):
            folder = self.personal / "sessions"
            folder.mkdir(exist_ok=True)
            (folder / "10.json").write_text(json.dumps({"tmux": value}))
            self.assertIsNone(self.sessions()[0]["tmux"], value)

    def test_a_lone_surrogate_is_printed_as_a_question_mark(self):
        out = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
        with contextlib.redirect_stdout(out):
            board.emit('{"needs": "' + json.loads('"\\ud800"') + '"}')
        out.flush()
        self.assertEqual(out.buffer.getvalue(), b'{"needs": "?"}')

    def test_digits_that_are_not_numbers(self):
        folder = self.home / ".cache" / "claude-usage"
        folder.mkdir(parents=True)
        (folder / "qwen-personal").write_text("\u00b2 \u00b3\n")
        self.assertIsNone(board.usage(self.home / ".cache", "qwen-personal")["five_hour"])

    def test_a_transcript_that_goes_away_while_the_folder_is_read(self):
        here = self.personal / "projects" / "-x"
        here.mkdir(parents=True)
        (here / "a.jsonl").write_text("{}\n")
        gone = here / "gone.jsonl"
        self.assertEqual(board.newest([gone, here / "a.jsonl"]), [here / "a.jsonl"])
        self.assertEqual(board.newest([gone]), [])

    def test_the_newest_transcript_of_a_folder_names_the_project(self):
        folder = self.personal / "projects" / "-x" / "chats"
        folder.mkdir(parents=True)
        mine, other = folder / "mine.jsonl", folder / "other.jsonl"
        mine.write_text(json.dumps({"cwd": str(self.alpha)}) + "\n")
        other.write_text(json.dumps({"cwd": str(self.plain)}) + "\n")
        os.utime(mine, (NOW, NOW))
        os.utime(other, (1, 1))
        self.assertEqual([p["name"] for p in self.collect()["projects"]], ["alpha"])
        os.utime(other, (NOW + 5, NOW + 5))
        self.assertEqual(self.collect()["projects"], [])

    def test_line_numbers_are_the_ones_nvim_counts(self):
        # U+2028 and a form feed end a line for str.splitlines, not for nvim
        (self.alpha / "ROADMAP.md").write_text(
            "# A\u2028\n\nx\x0cy\n\n## Waiting on you\n\n- [ ] one\n- [ ] two\n",
        )
        (self.alpha / "REVIEW.md").write_text("a\u2028b\n# Review: M3 Third\n")
        self.transcript(self.personal, self.alpha)
        project = self.collect()["projects"][0]
        self.assertEqual([w["line"] for w in project["waiting"]], [7, 8])
        self.assertEqual([r["line"] for r in project["reviews"]], [2])

    def test_a_lone_cr_does_not_end_a_line(self):
        # nvim counts only newlines; Path.read_text would turn a CR into a line break
        (self.alpha / "ROADMAP.md").write_bytes(
            b"# A\rb\n\n## Waiting on you\n\n- [ ] one\r\n- [ ] two\n"
        )
        self.transcript(self.personal, self.alpha)
        waiting = self.collect()["projects"][0]["waiting"]
        self.assertEqual([(w["line"], w["text"]) for w in waiting], [(5, "one"), (6, "two")])

    def test_a_milestone_marked_done_but_not_archived_is_done(self):
        (self.alpha / ".agent" / "milestones" / "M4-fourth.md").write_text(
            "# M4 Fourth\n\nStatus: done\n"
        )
        self.transcript(self.personal, self.alpha)
        project = self.collect()["projects"][0]
        self.assertEqual((project["done"], project["total"]), (3, 4))

    def test_a_short_transcript_keeps_its_first_message(self):
        folder = self.personal / "projects" / "-x" / "chats"
        folder.mkdir(parents=True)
        (folder / "abc.jsonl").write_text(
            json.dumps({"type": "user", "provenance": "real_user", "message": {"parts": [{"text": "the first words"}]}})
            + "\n"
            + json.dumps({"type": "assistant", "message": {"parts": [{"text": "reply"}]}})
            + "\n"
        )
        self.assertEqual(board.tail(self.home, "abc"), "you: the first words\n\nqwen: reply")

    def test_a_big_transcript_is_cut_in_the_middle_of_a_line(self):
        folder = self.personal / "projects" / "-x" / "chats"
        folder.mkdir(parents=True)
        entry = json.dumps({"type": "user", "provenance": "real_user", "message": {"parts": [{"text": "m" * 1000}]}}) + "\n"
        (folder / "abc.jsonl").write_text(entry * 400)
        self.assertEqual(len(board.tail(self.home, "abc").split("\n\n")), board.TAIL_MESSAGES)

    def test_a_line_separator_inside_a_message_does_not_split_it(self):
        folder = self.personal / "projects" / "-x" / "chats"
        folder.mkdir(parents=True)
        entry = {"type": "user", "provenance": "real_user", "message": {"parts": [{"text": "one\u2028two"}]}}
        (folder / "abc.jsonl").write_text(json.dumps(entry, ensure_ascii=False) + "\n")
        self.assertEqual(board.tail(self.home, "abc"), "you: one two")


class CommandTest(Fake):
    def run_board(self, *args):
        return subprocess.run(
            [sys.executable, "-I", str(SCRIPT), "--home", str(self.home), *args],
            capture_output=True,
            text=True,
            check=True,
        ).stdout

    def test_json_with_a_fake_sessions_list(self):
        self.transcript(self.personal, self.alpha)
        self.write_agents(
            **{
                "qwen": [
                    {
                        "pid": 1,
                        "cwd": str(self.alpha),
                        "kind": "interactive",
                        "startedAt": 1,
                        "sessionId": "a",
                        "status": "busy",
                    }
                ]
            }
        )
        out = json.loads(
            self.run_board("--json", "--agents-json", str(self.agents_file), "--now", str(NOW))
        )
        self.assertEqual(
            (out["now"], out["counts"]["working"], [p["name"] for p in out["projects"]]),
            (NOW, 1, ["alpha"]),
        )

    def test_tail(self):
        self.transcript(self.personal, self.alpha, session="abc")
        self.assertEqual(self.run_board("--tail", "abc").strip(), "you: hi")


class AheadTest(Fake):
    def test_a_milestone_run_ahead_is_a_session_of_its_project_and_asks_there(self):
        worktree = self.alpha / ".qwen" / "worktrees" / "ahead-M7"
        (worktree / ".agent" / "milestones").mkdir(parents=True)
        (worktree / "ROADMAP.md").write_text("# Alpha copy\n")
        data = self.collect(**{"qwen": [{
            "pid": 10, "cwd": str(worktree), "kind": "background", "startedAt": 1_000_000,
            "sessionId": "sid-a", "status": "waiting"}]})
        self.assertEqual(data["sessions"][0]["project"], "alpha")
        self.assertIn(("answer", "alpha"), [(r["kind"], r["project"]) for r in data["needs"]])
        self.assertNotIn("ahead-M7", [p["name"] for p in data["projects"]])
        self.assertEqual(data["counts"]["track"], 0)


class RefusalTest(Fake):
    """Transcript lines are invented fixtures, never real ones."""

    def refuse(self, config, session, n):
        lines = [
            {"type": "tool_result", "timestamp": "2026-11-03T10:01:00Z",
             "message": {"parts": [{"functionResponse": {"id": "t", "name": "run_shell_command",
                                                         "response": {"error": "refused by the safety safeguard: x"}}}]}}
        ] * n
        self.transcript(config, self.alpha, session=session, lines=lines)

    def agent(self, session):
        return {"pid": 10, "cwd": str(self.alpha), "kind": "interactive", "startedAt": 1_000_000,
                "sessionId": session, "name": "builder"}

    def test_a_refused_session_is_under_needs_you_with_the_hint(self):
        self.refuse(self.personal, "sid-1", 3)
        data = self.collect(**{"qwen": [self.agent("sid-1")]})
        row = next(r for r in data["needs"] if r["kind"] == "refused")
        self.assertEqual((row["title"], row["project"], row["session"]), ("builder", "alpha", "sid-1"))
        self.assertIn("auto mode refused 3 calls", row["detail"])
        self.assertIn("qwen --approval-mode default", row["hint"])
        self.assertEqual(data["counts"]["refused"], 1)

    def test_ten_refusals_say_it_stopped(self):
        self.refuse(self.personal, "sid-1", 10)
        row = self.collect(**{"qwen": [self.agent("sid-1")]})["needs"][0]
        self.assertTrue(row["stopped"])
        self.assertIn(", stopped", row["detail"])

    def test_a_refused_runner_is_listed_by_its_milestone(self):
        self.refuse(self.personal, "agent-1", 2)
        path = self.personal / "projects" / ("-" + str(self.alpha).strip("/").replace("/", "-")) / "chats" / "agent-1.jsonl"
        runner = {"id": "1", "project": "alpha", "project_path": str(self.alpha), "milestone": "M7", "transcript": str(path)}
        (row,) = board.refusal_rows([], [runner])
        self.assertEqual((row["title"], row["refused"], "session" in row), ("M7 runner", 2, False))

    def test_a_session_without_refusals_is_not_listed(self):
        self.transcript(self.personal, self.alpha, session="sid-1")
        data = self.collect(**{"qwen": [self.agent("sid-1")]})
        self.assertEqual([r for r in data["needs"] if r["kind"] == "refused"], [])
        self.assertEqual(data["counts"]["refused"], 0)


class LongSessionTest(Fake):
    """Transcript lines are invented fixtures, never real ones."""

    def agent(self, session):
        return {"pid": 10, "cwd": str(self.alpha), "kind": "interactive", "startedAt": 1_000_000, "sessionId": session}

    def long(self, days, compactions, **agent):
        stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(NOW - days * 86400 - 60))
        lines = [{"type": "user", "provenance": "real_user", "timestamp": stamp, "message": {"parts": [{"text": "hi"}]}}]
        lines += [{"type": "system", "subtype": "chat_compression"}] * compactions
        self.transcript(self.personal, self.alpha, session="sid-1", lines=lines)
        data = self.collect(**{"qwen": [{**self.agent("sid-1"), **agent}]})
        return data["sessions"][0]["long"]

    def test_a_main_session_three_days_old_shows_its_age(self):
        self.assertEqual(self.long(3, 0), {"note": "3d old", "hint": None})

    def test_four_compactions_add_the_count_and_suggest_a_fresh_session(self):
        found = self.long(5, 4)
        self.assertEqual(found["note"], "5d old, 4 compactions")
        self.assertIn("fresh session", found["hint"])

    def test_a_young_session_with_many_compactions_shows_the_count_only(self):
        self.assertEqual(self.long(0, 5)["note"], "5 compactions")

    def test_one_compaction_on_an_old_session_is_not_counted(self):
        self.assertEqual(self.long(4, 1)["note"], "4d old")

    def test_a_young_session_is_not_flagged(self):
        self.assertIsNone(self.long(1, 2))

    def test_a_background_session_is_not_flagged(self):
        self.assertIsNone(self.long(9, 12, kind="background"))


if __name__ == "__main__":
    unittest.main()
