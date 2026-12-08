import datetime
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import inbox_cap  # noqa: E402

HEAD = "# Inbox\n\nNotes for later.\n\n"
TODAY = datetime.date(2026, 11, 9)


def claude(day: int, word: str) -> str:
    return f"- Idea about {word} that\n  goes on. (Claude, 2026-10-{day:02d})\n"


class ParkTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.inbox = self.tmp / "INBOX.md"
        self.archive = self.tmp / ".agent" / "archive" / "inbox-parked.md"

    def park(self, body: str, cap: int = 2) -> list[str]:
        self.inbox.write_text(HEAD + body)
        return inbox_cap.park(self.inbox, self.archive, cap, TODAY)

    def test_under_the_cap_nothing_moves(self):
        self.assertEqual(self.park(claude(1, "alpha") + claude(2, "beta")), [])
        self.assertFalse(self.archive.exists())

    def test_oldest_moves_word_for_word_and_dated(self):
        moved = self.park(claude(5, "newer") + claude(1, "oldest") + claude(3, "middle"))
        self.assertEqual(moved, ["- Idea about oldest that"])
        text = self.inbox.read_text()
        self.assertNotIn("oldest", text)
        self.assertEqual(text, HEAD + claude(5, "newer") + claude(3, "middle"))
        parked = self.archive.read_text()
        self.assertIn("## Parked 2026-11-09\n\n" + claude(1, "oldest"), parked)

    def test_users_notes_and_unsigned_ones_never_move(self):
        user = "- My own idea\n  - detail I wrote\n"
        moved = self.park(user + claude(1, "alpha") + claude(2, "beta") + claude(3, "gamma"))
        self.assertEqual(moved, ["- Idea about alpha that"])
        self.assertIn("My own idea", self.inbox.read_text())

    def test_claude_note_the_user_replied_to_stays(self):
        replied = claude(1, "replied") + "  - but I think otherwise\n"
        moved = self.park(replied + claude(2, "beta") + claude(3, "gamma") + claude(4, "delta"))
        self.assertEqual(moved, ["- Idea about beta that", "- Idea about gamma that"])
        self.assertIn("replied", self.inbox.read_text())

    def test_claude_subbullets_move_with_their_note(self):
        note = claude(1, "first") + "  - checked later. (Claude, 2026-10-02)\n"
        self.park(note + claude(2, "beta") + claude(3, "gamma"))
        self.assertIn("checked later", self.archive.read_text())
        self.assertNotIn("checked later", self.inbox.read_text())

    def test_second_run_appends(self):
        self.park(claude(1, "alpha") + claude(2, "beta") + claude(3, "gamma"))
        self.inbox.write_text(self.inbox.read_text() + claude(4, "delta"))
        inbox_cap.park(self.inbox, self.archive, 2, TODAY)
        parked = self.archive.read_text()
        self.assertIn("alpha", parked)
        self.assertIn("beta", parked)
        self.assertEqual(parked.count("# Parked Inbox notes"), 1)

    def test_archive_search_finds_a_parked_note(self):
        """The search the roadmap and think skills do (a grep of .agent/archive/) finds it."""
        self.park(claude(1, "zebracrossing") + claude(2, "beta") + claude(3, "gamma"))
        found = subprocess.run(["grep", "-rl", "zebracrossing", str(self.archive.parent)],
                               capture_output=True, text=True).stdout
        self.assertEqual(found.strip(), str(self.archive))


if __name__ == "__main__":
    unittest.main()
