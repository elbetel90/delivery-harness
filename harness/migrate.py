"""Forward-only migrations. Applied files are not edited or run again."""

import hashlib
import sqlite3
from pathlib import Path

MIGRATIONS = Path(__file__).resolve().parent / "migrations"

_FORBIDDEN = ("drop ", "delete ", "truncate ")


def connect(database=":memory:"):
    connection = sqlite3.connect(database)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def _assert_additive(sql):
    for raw in sql.splitlines():
        line = raw.strip().lower()
        if not line or line.startswith("--"):
            continue
        if line.startswith(_FORBIDDEN):
            raise ValueError("migrations are additive and cannot remove rows")


def apply(connection, directory=None):
    """Apply pending migrations. A second call applies nothing."""
    root = Path(directory) if directory else MIGRATIONS
    connection.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        "id TEXT PRIMARY KEY, checksum TEXT NOT NULL)"
    )
    applied = {
        row["id"]: row["checksum"]
        for row in connection.execute("SELECT id, checksum FROM schema_migrations")
    }
    newly = []
    for path in sorted(root.glob("*.sql")):
        sql = path.read_text()
        _assert_additive(sql)
        digest = hashlib.sha256(sql.encode("utf-8")).hexdigest()
        previous = applied.get(path.name)
        if previous is not None:
            if previous != digest:
                raise RuntimeError("applied migration changed: %s" % path.name)
            continue
        connection.executescript(sql)
        connection.execute(
            "INSERT INTO schema_migrations (id, checksum) VALUES (?, ?)",
            (path.name, digest),
        )
        newly.append(path.name)
    connection.commit()
    return newly
