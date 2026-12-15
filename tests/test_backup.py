import sqlite3
import tempfile
import unittest
import os
from datetime import datetime, timezone
from pathlib import Path

from backup import create_backup


class BackupTests(unittest.TestCase):
    def test_backup_is_consistent_and_old_backups_are_pruned(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "giveaways.sqlite3"
            backups = root / "backups"
            with sqlite3.connect(source) as db:
                db.execute("CREATE TABLE sample (value TEXT)")
                db.execute("INSERT INTO sample VALUES ('persisted')")

            old_backup = backups / "giveaways-old.sqlite3"
            backups.mkdir()
            old_backup.touch()
            old_time = datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp()
            os.utime(old_backup, (old_time, old_time))
            now = datetime(2026, 2, 1, tzinfo=timezone.utc)

            result = create_backup(source, backups, retention_days=7, now=now)

            with sqlite3.connect(result) as db:
                self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                self.assertEqual(db.execute("SELECT value FROM sample").fetchone()[0], "persisted")
            self.assertFalse(old_backup.exists())
            self.assertEqual(len(list(backups.glob("giveaways-*.sqlite3"))), 1)

    def test_missing_database_fails_explicitly(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            with self.assertRaises(FileNotFoundError):
                create_backup(root / "missing.sqlite3", root / "backups")


if __name__ == "__main__":
    unittest.main()
