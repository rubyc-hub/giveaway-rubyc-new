import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "giveaways.sqlite3"
        self.path_patch = patch.dict(os.environ, {"DATABASE_PATH": str(self.db_path)})
        self.path_patch.start()
        import database

        database.DATABASE_PATH = self.db_path
        self.database = database
        database.initialize()

    def tearDown(self):
        self.path_patch.stop()
        self.temp_dir.cleanup()

    def test_entries_are_unique_and_only_active_giveaways_accept_them(self):
        giveaway_id = self.database.create_giveaway(1, 2, "Prize", 1, 3, 4_000_000_000)
        self.assertTrue(self.database.add_entry(giveaway_id, 42))
        self.assertFalse(self.database.add_entry(giveaway_id, 42))
        self.assertEqual(self.database.entry_ids(giveaway_id), [42])
        self.assertTrue(self.database.finish_giveaway(giveaway_id, [42]))
        self.assertFalse(self.database.add_entry(giveaway_id, 43))

    def test_metrics_and_giveaway_listing_include_participant_counts(self):
        first = self.database.create_giveaway(1, 2, "Prize 1", 1, 3, 4_000_000_000)
        second = self.database.create_giveaway(1, 2, "Prize 2", 2, 3, 4_000_000_000)
        self.database.add_entry(first, 42)
        self.database.add_entry(second, 43)
        self.database.finish_giveaway(second, [43])

        rows = {row["id"]: row for row in self.database.list_giveaways()}
        self.assertEqual(rows[first]["entrant_count"], 1)
        self.assertEqual(rows[second]["entrant_count"], 1)
        self.assertEqual(
            self.database.metrics(),
            {
                "active_giveaways": 1,
                "ended_giveaways": 1,
                "active_entries": 1,
                "total_entries": 2,
            },
        )


if __name__ == "__main__":
    unittest.main()
