"""Store the first deliver result and return it for the same request id.

The row is reserved before the downstream call. A second call does not call
downstream again. The payload is stored and is not written to the log.
"""

import json
import os

from harness.config import load_config
from harness.log import emit
from harness.migrate import apply, connect

_STATUSES = ("handled", "deferred", "rejected")
_REQUIRED = ("product_id", "request_id", "kind", "virtual_now")


def deliver(arguments, connection=None, downstream=None):
    """Return the stored result, or raise ValueError when the call is refused."""
    _validate(arguments)
    if downstream is None:
        downstream = _no_live_version
    owned = connection is None
    if owned:
        connection = _open_configured()
    try:
        return _reserve(connection, arguments, downstream)
    finally:
        if owned:
            connection.close()


def deliver_tool(arguments):
    """Tool adapter. A refused delivery is an error string and writes no row."""
    try:
        return deliver(arguments)
    except ValueError as error:
        return str(error)


def _no_live_version(_arguments):
    return {
        "status": "rejected",
        "summary": "no live version",
        "served_by_version": None,
    }


def _validate(arguments):
    if not isinstance(arguments, dict):
        raise ValueError("deliver arguments must be an object")
    missing = [name for name in _REQUIRED if _blank(arguments.get(name))]
    if "payload" not in arguments or arguments.get("payload") is None:
        missing.append("payload")
    if missing:
        raise ValueError("missing " + ", ".join(missing))


def _blank(value):
    return not isinstance(value, str) or value.strip() == ""


def _open_configured():
    database = load_config(os.environ).database_url
    if not database:
        raise ValueError("database is not configured")
    connection = connect(database)
    apply(connection)
    return connection


def _reserve(connection, arguments, downstream):
    connection.isolation_level = None
    product_id = arguments["product_id"]
    request_id = arguments["request_id"]
    connection.execute("BEGIN IMMEDIATE")
    try:
        existing = _lookup(connection, product_id, request_id)
        if existing is not None and existing["status"]:
            connection.execute("ROLLBACK")
            return json.loads(existing["first_result"])
        if existing is None:
            connection.execute(
                "INSERT INTO deliveries ("
                "product_id, request_id, kind, virtual_now, payload"
                ") VALUES (?, ?, ?, ?, ?)",
                (
                    product_id,
                    request_id,
                    arguments["kind"],
                    arguments["virtual_now"],
                    _payload_text(arguments["payload"]),
                ),
            )
        result = downstream(arguments)
        body = _checked_body(request_id, result)
        connection.execute(
            "UPDATE deliveries SET status = ?, summary = ?, served_by_version = ?, "
            "first_result = ? WHERE product_id = ? AND request_id = ?",
            (
                body["status"],
                body["summary"],
                body["served_by_version"],
                json.dumps(body, sort_keys=True, separators=(",", ":")),
                product_id,
                request_id,
            ),
        )
        connection.execute("COMMIT")
    except Exception:
        connection.execute("ROLLBACK")
        raise
    emit(
        "info",
        event="deliver",
        product_id=product_id,
        request_id=request_id,
        version=body["served_by_version"],
    )
    return body


def _lookup(connection, product_id, request_id):
    return connection.execute(
        "SELECT status, first_result FROM deliveries "
        "WHERE product_id = ? AND request_id = ?",
        (product_id, request_id),
    ).fetchone()


def _checked_body(request_id, result):
    if not isinstance(result, dict) or result.get("status") not in _STATUSES:
        raise ValueError("status must be handled, deferred, or rejected")
    return {
        "request_id": request_id,
        "status": result["status"],
        "served_by_version": result.get("served_by_version"),
        "summary": result.get("summary"),
    }


def _payload_text(payload):
    if isinstance(payload, str):
        return payload
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))
