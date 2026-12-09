import datetime
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "milestone-flow" / "scripts"))
import inbox_cap  # noqa: E402

HEAD = "# Inbox\n\nNotes for later.\n\n"
TODAY = datetime.date(2026, 11, 9)


def codex(day: int, word: str) -> str:
    return f"- Idea about {word} that\n  goes on. (Codex, 2026-10-{day:02d})\n"


class ParkTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.inbox = self.tmp / "INBOX.md"
        self.archive = self.tmp / ".agent" / "archive" / "inbox-parked.md"

    def park(self, body: str, cap: int = 2) -> list[str]:
        self.inbox.write_text(HEAD + body)
        return inbox_cap.park(self.inbox, self.archive, cap, TODAY)

    def test_under_the_cap_nothing_moves(self):
        self.assertEqual(self.park(codex(1, "alpha") + codex(2, "beta")), [])
        self.assertFalse(self.archive.exists())

    def test_oldest_moves_word_for_word_and_dated(self):
        moved = self.park(codex(5, "newer") + codex(1, "oldest") + codex(3, "middle"))
        self.assertEqual(moved, ["- Idea about oldest that"])
        text = self.inbox.read_text()
        self.assertNotIn("oldest", text)
        self.assertEqual(text, HEAD + codex(5, "newer") + codex(3, "middle"))
        parked = self.archive.read_text()
        self.assertIn("## Parked 2026-11-09\n\n" + codex(1, "oldest"), parked)

    def test_users_notes_and_unsigned_ones_never_move(self):
        user = "- My own idea\n  - detail I wrote\n"
        moved = self.park(user + codex(1, "alpha") + codex(2, "beta") + codex(3, "gamma"))
        self.assertEqual(moved, ["- Idea about alpha that"])
        self.assertIn("My own idea", self.inbox.read_text())

    def test_codex_note_the_user_replied_to_stays(self):
        replied = codex(1, "replied") + "  - but I think otherwise\n"
        moved = self.park(replied + codex(2, "beta") + codex(3, "gamma") + codex(4, "delta"))
        self.assertEqual(moved, ["- Idea about beta that", "- Idea about gamma that"])
        self.assertIn("replied", self.inbox.read_text())

    def test_codex_subbullets_move_with_their_note(self):
        note = codex(1, "first") + "  - checked later. (Codex, 2026-10-02)\n"
        self.park(note + codex(2, "beta") + codex(3, "gamma"))
        self.assertIn("checked later", self.archive.read_text())
        self.assertNotIn("checked later", self.inbox.read_text())

    def test_second_run_appends(self):
        self.park(codex(1, "alpha") + codex(2, "beta") + codex(3, "gamma"))
        self.inbox.write_text(self.inbox.read_text() + codex(4, "delta"))
        inbox_cap.park(self.inbox, self.archive, 2, TODAY)
        parked = self.archive.read_text()
        self.assertIn("alpha", parked)
        self.assertIn("beta", parked)
        self.assertEqual(parked.count("# Parked Inbox notes"), 1)

    def test_archive_search_finds_a_parked_note(self):
        """The search the roadmap and think skills do (a grep of .agent/archive/) finds it."""
        self.park(codex(1, "zebracrossing") + codex(2, "beta") + codex(3, "gamma"))
        found = subprocess.run(["grep", "-rl", "zebracrossing", str(self.archive.parent)],
                               capture_output=True, text=True).stdout
        self.assertEqual(found.strip(), str(self.archive))

    def test_agent_and_legacy_claude_signatures_also_count(self):
        body = (
            "- Older agent idea (Agent, 2026-10-01)\n"
            "- Legacy claude idea (Claude, 2026-10-02)\n"
            + codex(3, "gamma")
        )
        moved = self.park(body, cap=2)
        self.assertEqual(moved, ["- Older agent idea (Agent, 2026-10-01)"])


if __name__ == "__main__":
    unittest.main()
