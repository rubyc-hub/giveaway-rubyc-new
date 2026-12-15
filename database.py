import json
import os
import sqlite3
import time
from pathlib import Path


DATABASE_PATH = Path(os.getenv("DATABASE_PATH", "data/giveaways.sqlite3"))


def connect() -> sqlite3.Connection:
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DATABASE_PATH, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA foreign_keys=ON")
    return connection


def initialize() -> None:
    with connect() as db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS giveaways (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                message_id INTEGER UNIQUE,
                prize TEXT NOT NULL,
                winner_count INTEGER NOT NULL,
                creator_id INTEGER NOT NULL,
                ends_at INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                winners_json TEXT NOT NULL DEFAULT '[]',
                created_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS entries (
                giveaway_id INTEGER NOT NULL REFERENCES giveaways(id) ON DELETE CASCADE,
                user_id INTEGER NOT NULL,
                PRIMARY KEY (giveaway_id, user_id)
            );
            """
        )


def create_giveaway(
    guild_id: int,
    channel_id: int,
    prize: str,
    winner_count: int,
    creator_id: int,
    ends_at: int,
) -> int:
    with connect() as db:
        cursor = db.execute(
            """INSERT INTO giveaways
               (guild_id, channel_id, prize, winner_count, creator_id, ends_at, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (guild_id, channel_id, prize, winner_count, creator_id, ends_at, int(time.time())),
        )
        return int(cursor.lastrowid)


def set_message_id(giveaway_id: int, message_id: int) -> None:
    with connect() as db:
        db.execute("UPDATE giveaways SET message_id = ? WHERE id = ?", (message_id, giveaway_id))


def get_giveaway(giveaway_id: int) -> sqlite3.Row | None:
    with connect() as db:
        return db.execute("SELECT * FROM giveaways WHERE id = ?", (giveaway_id,)).fetchone()


def active_giveaways() -> list[sqlite3.Row]:
    with connect() as db:
        return db.execute("SELECT * FROM giveaways WHERE status = 'active'").fetchall()


def add_entry(giveaway_id: int, user_id: int) -> bool:
    with connect() as db:
        giveaway = db.execute(
            "SELECT status, ends_at FROM giveaways WHERE id = ?", (giveaway_id,)
        ).fetchone()
        if not giveaway or giveaway["status"] != "active" or giveaway["ends_at"] <= int(time.time()):
            return False
        cursor = db.execute(
            "INSERT OR IGNORE INTO entries (giveaway_id, user_id) VALUES (?, ?)",
            (giveaway_id, user_id),
        )
        return cursor.rowcount == 1


def remove_entry(giveaway_id: int, user_id: int) -> bool:
    with connect() as db:
        cursor = db.execute(
            "DELETE FROM entries WHERE giveaway_id = ? AND user_id = ?",
            (giveaway_id, user_id),
        )
        return cursor.rowcount == 1


def entry_ids(giveaway_id: int) -> list[int]:
    with connect() as db:
        rows = db.execute(
            "SELECT user_id FROM entries WHERE giveaway_id = ? ORDER BY user_id", (giveaway_id,)
        ).fetchall()
        return [int(row["user_id"]) for row in rows]


def finish_giveaway(giveaway_id: int, winners: list[int]) -> bool:
    with connect() as db:
        cursor = db.execute(
            """UPDATE giveaways SET status = 'ended', winners_json = ?
               WHERE id = ? AND status = 'active'""",
            (json.dumps(winners), giveaway_id),
        )
        return cursor.rowcount == 1


def list_giveaways(limit: int = 500) -> list[sqlite3.Row]:
    with connect() as db:
        return db.execute(
            """SELECT g.*, COUNT(e.user_id) AS entrant_count
               FROM giveaways g LEFT JOIN entries e ON e.giveaway_id = g.id
               GROUP BY g.id ORDER BY g.created_at DESC LIMIT ?""",
            (limit,),
        ).fetchall()


def metrics() -> dict[str, int]:
    with connect() as db:
        row = db.execute(
            """SELECT
                   (SELECT COUNT(*) FROM giveaways WHERE status = 'active') AS active_giveaways,
                   (SELECT COUNT(*) FROM giveaways WHERE status = 'ended') AS ended_giveaways,
                   (SELECT COUNT(*) FROM entries e JOIN giveaways g ON g.id = e.giveaway_id
                    WHERE g.status = 'active') AS active_entries,
                   (SELECT COUNT(*) FROM entries) AS total_entries"""
        ).fetchone()
        return {key: int(row[key]) for key in row.keys()}
