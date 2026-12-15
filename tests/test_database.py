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

    def test_dashboard_request_queue_lifecycle(self):
        request_id = self.database.enqueue("end", {"giveaway_id": 7})
        request = self.database.next_request()
        self.assertEqual(request["id"], request_id)
        self.assertEqual(request["status"], "pending")
        self.database.update_request(request_id, "failed", "not active")
        self.assertIsNone(self.database.next_request())
        self.assertEqual(self.database.recent_requests()[0]["error"], "not active")


if __name__ == "__main__":
    unittest.main()
