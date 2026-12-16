"""Read one order's state from the database.

An unknown order id is a not-found error. The stored state is returned as
written, including failed. Tokens on the run are not copied into the result.
"""

import os

from harness.config import load_config
from harness.migrate import apply, connect

NOT_FOUND = "order not found"


def order_status(arguments, connection=None):
    """Return state, stage, note, and release. Raise ValueError when refused."""
    if not isinstance(arguments, dict) or _blank(arguments.get("order_id")):
        raise ValueError("missing order_id")
    owned = connection is None
    if owned:
        connection = _open_configured()
    try:
        return _read(connection, arguments["order_id"])
    finally:
        if owned:
            connection.close()


def order_status_tool(arguments):
    """Tool adapter. A missing or unknown order is an error string."""
    try:
        return order_status(arguments)
    except ValueError as error:
        return str(error)


def _read(connection, order_id):
    row = connection.execute(
        "SELECT orders.state, orders.stage, orders.note, orders.release_snapshot, "
        "runs.factory_token, runs.app_token "
        "FROM orders LEFT JOIN runs ON runs.run_id = orders.run_id "
        "WHERE COALESCE(orders.world_order_id, orders.order_id) = ? "
        "ORDER BY orders.accepted_at DESC, orders.rowid DESC LIMIT 1",
        (order_id,),
    ).fetchone()
    if row is None:
        raise ValueError(NOT_FOUND)
    secrets = (row["factory_token"], row["app_token"])
    result = {"state": row["state"]}
    for key, value in (
        ("stage", row["stage"]),
        ("note", _clean(row["note"], secrets)),
        ("release", _clean(row["release_snapshot"], secrets)),
    ):
        if isinstance(value, str) and value.strip() != "":
            result[key] = value
    return result


def _clean(value, secrets):
    if not isinstance(value, str) or value.strip() == "":
        return None
    for secret in secrets:
        if secret:
            value = value.replace(secret, "")
    if value.strip() == "":
        return None
    return value


def _blank(value):
    return not isinstance(value, str) or value.strip() == ""


def _open_configured():
    database = load_config(os.environ).database_url
    if not database:
        raise ValueError("database is not configured")
    connection = connect(database)
    apply(connection)
    return connection
