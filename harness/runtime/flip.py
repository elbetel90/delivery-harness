"""Move the live pointer after health. The previous process keeps running.

Flip writes the pointer through the existing one-transaction move. It does
not stop a process. A failed smoke puts the pointer back where it was.
"""

from harness.releases import move_pointer

NOT_HEALTHY = "release is not healthy"


def flip(connection, product_id, version):
    """Make a healthy release live. An unhealthy release leaves the pointer."""
    row = connection.execute(
        "SELECT healthy FROM releases WHERE product_id = ? AND version = ?",
        (product_id, version),
    ).fetchone()
    if row is None:
        raise ValueError("release not found")
    if not row["healthy"]:
        raise ValueError(NOT_HEALTHY)
    return move_pointer(product_id, version, connection)


def restore_pointer(connection, product_id, previous):
    """Put the pointer back. None clears it. The failed release is not left live."""
    if previous is not None:
        return move_pointer(product_id, previous, connection)
    connection.isolation_level = None
    connection.execute("BEGIN IMMEDIATE")
    try:
        connection.execute(
            "UPDATE products SET live_version_id = NULL, previous_version_id = NULL "
            "WHERE product_id = ?",
            (product_id,),
        )
        connection.execute(
            "DELETE FROM live_pointers WHERE product_id = ?",
            (product_id,),
        )
        connection.execute(
            "UPDATE releases SET live = 0 WHERE product_id = ?",
            (product_id,),
        )
        connection.execute("COMMIT")
    except Exception:
        connection.execute("ROLLBACK")
        raise
    return {"live_version_id": None, "previous_version_id": None}
