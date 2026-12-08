import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "skills" / "track" / "start_track.py"
sys.path.insert(0, str(SCRIPT.parent))

import start_track  # noqa: E402


class StartTrackTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.main = Path(self.tmp.name)
        subprocess.run(["git", "init", "-q", str(self.main)], check=True)

    def tearDown(self):
        self.tmp.cleanup()

    def settings(self):
        return json.loads((self.main / ".claude" / "settings.local.json").read_text())

    def test_slug(self):
        self.assertEqual(start_track.slugify("Books in an Armchair!"), "books-in-an-armchair")

    def test_slug_is_cut_before_it_is_stripped_and_can_be_empty(self):
        self.assertFalse(start_track.slugify("a" * 39 + " bcd").endswith("-"))
        self.assertEqual(start_track.slugify("Привет"), "")

    def test_a_settings_file_that_is_not_json_is_an_error_not_a_crash(self):
        folder = self.main / ".claude"
        folder.mkdir()
        (folder / "settings.local.json").write_text("{nope")
        with self.assertRaises(ValueError):
            start_track.ensure_settings(self.main)

    def test_an_existing_track_is_not_started_over(self):
        (self.main / ".claude" / "worktrees" / "track-x").mkdir(parents=True)
        done = subprocess.run([sys.executable, str(SCRIPT), "--slug", "x", "--idea", "q"], cwd=self.main)
        self.assertEqual(done.returncode, 2)

    def test_settings_are_created(self):
        self.assertTrue(start_track.ensure_settings(self.main))
        self.assertEqual(self.settings(), {"worktree": {"baseRef": "head"}})

    def test_settings_are_merged_not_replaced(self):
        folder = self.main / ".claude"
        folder.mkdir()
        (folder / "settings.local.json").write_text('{"skillOverrides": {}, "worktree": {"x": 1}}')
        start_track.ensure_settings(self.main)
        self.assertEqual(
            self.settings(), {"skillOverrides": {}, "worktree": {"x": 1, "baseRef": "head"}}
        )

    def test_settings_already_right_are_left_alone(self):
        start_track.ensure_settings(self.main)
        self.assertFalse(start_track.ensure_settings(self.main))

    def test_worktrees_are_hidden_once(self):
        start_track.hide_worktrees(self.main)
        start_track.hide_worktrees(self.main)
        exclude = (self.main / ".git" / "info" / "exclude").read_text().splitlines()
        self.assertEqual(exclude.count(".claude/worktrees/"), 1)

    def test_the_prompt_carries_the_rules(self):
        text = start_track.prompt(self.main, "why-x", "why x", ["data/catalog/"], gpu_free=False)
        for part in ("why x", str(self.main), "data/catalog/", "CPU only", "Never push", "TRACK.md", "(you) <what it was for>",
                     f"{self.main.name}: track why-x is done — TRACK.md", "PushNotification"):
            self.assertIn(part, text)

    def test_it_starts_claude_in_a_named_worktree(self):
        log = self.main / "args.json"
        fake = self.main / "fake"
        fake.write_text(
            f"#!{sys.executable}\nimport json, sys\njson.dump(sys.argv[1:], open({str(log)!r}, 'w'))\n"
        )
        fake.chmod(0o755)
        subprocess.run(
            [sys.executable, str(SCRIPT), "--slug", "Look Here", "--idea", "why x"],
            cwd=self.main,
            env={"PATH": "/usr/bin:/bin", "CLAUDE_BIN": str(fake)},
            check=True,
        )
        args = json.loads(log.read_text())
        self.assertEqual(args[:3], ["--bg", "--worktree", "track-look-here"])
        self.assertEqual(args[3], "--settings")
        self.assertEqual(json.loads(args[4]), {"permissions": {"denyInsteadOfPrompting": True}})
        self.assertEqual(args[5:7], ["--permission-mode", "auto"])
        self.assertEqual(args[7:9], ["--name", "track-look-here"])
        self.assertIn("why x", args[9])
        self.assertEqual(self.settings()["worktree"]["baseRef"], "head")


if __name__ == "__main__":
    unittest.main()
