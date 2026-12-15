import os
import sqlite3
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path


def create_backup(
    source_path: Path,
    backup_dir: Path,
    retention_days: int = 30,
    now: datetime | None = None,
) -> Path:
    if retention_days < 1:
        raise ValueError("retention_days must be at least one")
    if not source_path.is_file():
        raise FileNotFoundError(f"SQLite database not found: {source_path}")

    backup_dir.mkdir(parents=True, exist_ok=True)
    timestamp = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).strftime(
        "%Y%m%dT%H%M%S%fZ"
    )
    destination = backup_dir / f"giveaways-{timestamp}.sqlite3"
    with tempfile.NamedTemporaryFile(
        prefix=".giveaways-", suffix=".tmp", dir=backup_dir, delete=False
    ) as temporary_file:
        temporary_path = Path(temporary_file.name)

    try:
        with sqlite3.connect(source_path) as source, sqlite3.connect(temporary_path) as target:
            source.backup(target)
            result = target.execute("PRAGMA integrity_check").fetchone()
            if not result or result[0] != "ok":
                raise RuntimeError(f"Backup integrity check failed: {result}")
        os.replace(temporary_path, destination)
    except Exception:
        temporary_path.unlink(missing_ok=True)
        raise

    cutoff = (now or datetime.now(timezone.utc)).timestamp() - retention_days * 86400
    for old_backup in backup_dir.glob("giveaways-*.sqlite3"):
        if old_backup != destination and old_backup.stat().st_mtime < cutoff:
            old_backup.unlink()
    return destination


if __name__ == "__main__":
    source = Path(os.getenv("DATABASE_PATH", "data/giveaways.sqlite3"))
    destination = Path(os.getenv("BACKUP_DIR", "/var/backups/giveaway-bot"))
    retention = int(os.getenv("BACKUP_RETENTION_DAYS", "30"))
    result = create_backup(source, destination, retention)
    print(f"SQLite backup created: {result}")
