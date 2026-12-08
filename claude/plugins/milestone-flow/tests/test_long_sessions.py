import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import long_sessions  # noqa: E402

NOW = 1_800_000_000
DAY = 86400


def stamp(days_ago):
    return datetime.fromtimestamp(NOW - days_ago * DAY, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def entry(days_ago):
    return {"type": "user", "timestamp": stamp(days_ago), "message": {"content": "hi"}}


def compaction(days_ago=0):
    return {"type": "system", "subtype": "compact_boundary", "timestamp": stamp(days_ago), "compactMetadata": {"trigger": "auto"}}


def write(lines):
    tmp = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
    tmp.write("\n".join(json.dumps(x) for x in lines) + "\n")
    tmp.close()
    return Path(tmp.name)


class ReadTest(unittest.TestCase):
    def test_start_is_the_first_timestamp_and_compactions_are_counted(self):
        path = write([{"type": "mode"}, entry(5), compaction(), entry(1), compaction()])
        found = long_sessions.read(path)
        self.assertEqual(found["compactions"], 2)
        self.assertEqual(found["started"], NOW - 5 * DAY)

    def test_text_that_only_mentions_a_compaction_is_not_one(self):
        said = {"type": "user", "timestamp": stamp(1), "message": {"content": 'the "subtype":"compact_boundary" line'}}
        self.assertEqual(long_sessions.read(write([said]))["compactions"], 0)

    def test_a_missing_file_is_empty(self):
        self.assertEqual(long_sessions.read(Path("/nonexistent.jsonl")), {"started": None, "compactions": 0})


class FlagTest(unittest.TestCase):
    def flag(self, days, compactions):
        return long_sessions.flag({"started": NOW - days * DAY - 60, "compactions": compactions}, NOW)

    def test_two_days_and_three_compactions_is_not_flagged(self):
        self.assertIsNone(self.flag(2, 3))

    def test_three_days_shows_the_age_only(self):
        self.assertEqual(self.flag(3, 0), {"days": 3, "compactions": 0, "fresh": False})

    def test_four_compactions_suggest_a_fresh_session(self):
        self.assertEqual(self.flag(1, 4), {"days": 1, "compactions": 4, "fresh": True})

    def test_no_start_is_flagged_by_compactions_alone(self):
        self.assertEqual(long_sessions.flag({"started": None, "compactions": 9}, NOW), {"days": 0, "compactions": 9, "fresh": True})
        self.assertIsNone(long_sessions.flag({"started": None, "compactions": 2}, NOW))

    def test_a_nested_entry_that_embeds_a_compaction_is_not_one(self):
        nested = {"type": "progress", "data": {"type": "system", "subtype": "compact_boundary"}}
        self.assertEqual(long_sessions.read(write([nested]))["compactions"], 0)


if __name__ == "__main__":
    unittest.main()
