"""Forward-only migrations. Applied files are not edited or run again."""

import contextlib
import hashlib
import sqlite3
from pathlib import Path

try:
    import fcntl
except ImportError:  # not on POSIX: one process migrates at a time by convention
    fcntl = None

MIGRATIONS = Path(__file__).resolve().parent / "migrations"

_FORBIDDEN = ("drop ", "delete ", "truncate ")


def connect(database=":memory:"):
    """The relay and the worker share one file: WAL and a busy timeout."""
    connection = sqlite3.connect(database, timeout=10, check_same_thread=False)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 10000")
    if database != ":memory:" and not str(database).startswith("file::memory:"):
        connection.execute("PRAGMA journal_mode = WAL")
    return connection


def _assert_additive(sql):
    for raw in sql.splitlines():
        line = raw.strip().lower()
        if not line or line.startswith("--"):
            continue
        if line.startswith(_FORBIDDEN):
            raise ValueError("migrations are additive and cannot remove rows")


def apply(connection, directory=None):
    """Apply pending migrations. A second call applies nothing.

    The relay and the worker may both start on a fresh file. A lock file
    beside the database lets one of them migrate; the other then sees the
    migrations recorded and applies nothing.
    """
    with _migration_lock(connection):
        return _apply(connection, directory)


@contextlib.contextmanager
def _migration_lock(connection):
    path = _database_file(connection)
    if not path or fcntl is None:
        yield
        return
    with open(path + ".migrate-lock", "a") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _database_file(connection):
    for row in connection.execute("PRAGMA database_list"):
        if row[1] == "main":
            return row[2] or None
    return None


def _apply(connection, directory):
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
