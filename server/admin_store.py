"""Persistent parent sessions and background jobs for Little Learners."""
import json
import os
import pwd
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

DATA_ROOT = Path(os.environ.get("LITTLE_SOUNDS_DATA", "/var/lib/little-sounds"))
ADMIN_ROOT = DATA_ROOT / "admin"
DATABASE = ADMIN_ROOT / "admin.sqlite3"
PRIVATE_ROOT = ADMIN_ROOT / "private"
KEY_REQUEST = PRIVATE_ROOT / "openai-key"
JOB_ROOT = Path(os.environ.get("LITTLE_LEARNERS_JOB_ROOT", "/var/lib/little-sounds-jobs"))
COMMANDS = {"backup", "generate-stickers", "generate-book", "narrate-books", "cache-phonics"}


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def database():
    connection = sqlite3.connect(DATABASE, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA busy_timeout=30000")
    connection.execute("PRAGMA journal_mode=WAL")
    if os.geteuid() == 0:
        owner = pwd.getpwnam("www-data")
        for path in ADMIN_ROOT.glob("admin.sqlite3*"):
            os.chown(path, owner.pw_uid, owner.pw_gid)
            path.chmod(0o660)
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def initialise():
    ADMIN_ROOT.mkdir(parents=True, exist_ok=True)
    PRIVATE_ROOT.mkdir(mode=0o700, exist_ok=True)
    with database() as connection:
        connection.executescript("""
            CREATE TABLE IF NOT EXISTS admin_sessions (
                token TEXT PRIMARY KEY,
                device_token TEXT NOT NULL,
                expires_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS admin_attempts (
                identity TEXT PRIMARY KEY,
                count INTEGER NOT NULL DEFAULT 0,
                locked_until INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS admin_jobs (
                id TEXT PRIMARY KEY,
                command TEXT NOT NULL,
                payload TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'queued',
                created_at TEXT NOT NULL,
                started_at TEXT,
                completed_at TEXT,
                progress INTEGER NOT NULL DEFAULT 0,
                label TEXT NOT NULL DEFAULT 'Waiting for the background worker',
                error TEXT
            );
            CREATE TABLE IF NOT EXISTS admin_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
        """)


def set_meta(connection, key, value):
    connection.execute(
        "INSERT INTO admin_meta(key,value) VALUES(?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, json.dumps(value)),
    )


def get_meta(connection, key, default=None):
    row = connection.execute("SELECT value FROM admin_meta WHERE key=?", (key,)).fetchone()
    return json.loads(row["value"]) if row else default
