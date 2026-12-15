"""Product releases and the one live pointer.

A release row is not live until the pointer moves. The move writes the
product, the pointer, and the release flags in one transaction. Readers
ask the pointer which version is live. They do not pick the newest row.
"""

import os

from harness.config import load_config
from harness.migrate import apply, connect

NOT_FOUND = "product not found"
MISSING_RELEASE = "release not found"
ALREADY_LIVE = "release is already live"
DUPLICATE = "release already exists"


def add_release(
    product_id,
    version,
    repo_url,
    commit_sha,
    image_digest=None,
    notes=None,
    healthy=False,
    connection=None,
):
    """Insert one release. The pointer is unchanged and the row is not live."""
    _require(product_id, "product_id")
    _require(version, "version")
    _require(repo_url, "repo_url")
    _require(commit_sha, "commit_sha")
    if not isinstance(healthy, bool):
        raise ValueError("healthy must be true or false")
    owned = connection is None
    if owned:
        connection = _open_configured()
    try:
        return _insert(
            connection,
            product_id,
            version,
            repo_url,
            commit_sha,
            _optional(image_digest, "image_digest"),
            _optional(notes, "notes"),
            1 if healthy else 0,
        )
    finally:
        if owned:
            connection.close()


def move_pointer(product_id, version, connection=None):
    """Make version the only live release. previous is the one it replaced."""
    _require(product_id, "product_id")
    _require(version, "version")
    owned = connection is None
    if owned:
        connection = _open_configured()
    try:
        return _move(connection, product_id, version)
    finally:
        if owned:
            connection.close()


def live_version(product_id, connection=None):
    """Return the pointer's version, or None when nothing is live."""
    _require(product_id, "product_id")
    owned = connection is None
    if owned:
        connection = _open_configured()
    try:
        row = connection.execute(
            "SELECT live_version_id FROM live_pointers WHERE product_id = ?",
            (product_id,),
        ).fetchone()
    finally:
        if owned:
            connection.close()
    if row is None:
        return None
    return row["live_version_id"]


def _insert(connection, product_id, version, repo_url, commit_sha, image_digest, notes, healthy):
    product = connection.execute(
        "SELECT product_id FROM products WHERE product_id = ?",
        (product_id,),
    ).fetchone()
    if product is None:
        raise ValueError(NOT_FOUND)
    existing = connection.execute(
        "SELECT id FROM releases WHERE product_id = ? AND version = ?",
        (product_id, version),
    ).fetchone()
    if existing is not None:
        raise ValueError(DUPLICATE)
    connection.execute(
        "INSERT INTO releases ("
        "product_id, version, repo_url, commit_sha, image_digest, notes, healthy, live"
        ") VALUES (?, ?, ?, ?, ?, ?, ?, 0)",
        (product_id, version, repo_url, commit_sha, image_digest, notes, healthy),
    )
    return {"product_id": product_id, "version": version, "live": False}


def _move(connection, product_id, version):
    connection.isolation_level = None
    connection.execute("BEGIN IMMEDIATE")
    try:
        result = _write_pointer(connection, product_id, version)
        connection.execute("COMMIT")
    except Exception:
        connection.execute("ROLLBACK")
        raise
    return result


def _write_pointer(connection, product_id, version):
    product = connection.execute(
        "SELECT live_version_id FROM products WHERE product_id = ?",
        (product_id,),
    ).fetchone()
    if product is None:
        raise ValueError(NOT_FOUND)
    release = connection.execute(
        "SELECT version FROM releases WHERE product_id = ? AND version = ?",
        (product_id, version),
    ).fetchone()
    if release is None:
        raise ValueError(MISSING_RELEASE)
    current = product["live_version_id"]
    if current == version:
        raise ValueError(ALREADY_LIVE)
    connection.execute(
        "UPDATE products SET previous_version_id = ?, live_version_id = ? "
        "WHERE product_id = ?",
        (current, version, product_id),
    )
    connection.execute(
        "INSERT INTO live_pointers (product_id, live_version_id, previous_version_id) "
        "VALUES (?, ?, ?) "
        "ON CONFLICT(product_id) DO UPDATE SET "
        "live_version_id = excluded.live_version_id, "
        "previous_version_id = excluded.previous_version_id",
        (product_id, version, current),
    )
    connection.execute(
        "UPDATE releases SET live = 0 WHERE product_id = ?",
        (product_id,),
    )
    cursor = connection.execute(
        "UPDATE releases SET live = 1 WHERE product_id = ? AND version = ?",
        (product_id, version),
    )
    if cursor.rowcount != 1:
        raise ValueError("pointer would not leave exactly one live release")
    return {"live_version_id": version, "previous_version_id": current}


def _require(value, name):
    if not isinstance(value, str) or value.strip() == "":
        raise ValueError("missing " + name)


def _optional(value, name):
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(name + " must be a string")
    if value.strip() == "":
        return None
    return value


def _open_configured():
    database = load_config(os.environ).database_url
    if not database:
        raise ValueError("database is not configured")
    connection = connect(database)
    apply(connection)
    return connection
