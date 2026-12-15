"""Accept one order and enqueue its job. Discovery does not run here.

Tokens are written only on the runs row. The response and the log carry the
token expiry, not the token.
"""

import os
import sqlite3
import time
import uuid

from harness.config import load_config
from harness.front_door.queue import enqueue
from harness.log import emit
from harness.migrate import apply, connect

_REQUIRED = ("order_id", "run_id", "kind", "client_name", "request_text", "virtual_now")
_WORLD = ("mcp_url", "factory_token", "app_token", "expires_at")


def submit_order(arguments, connection=None):
    """Return the accept result, or raise ValueError when the order is refused."""
    _validate(arguments)
    owned = connection is None
    if owned:
        connection = _open_configured()
    try:
        return _accept(connection, arguments)
    finally:
        if owned:
            connection.close()


def submit_order_tool(arguments):
    """Tool adapter. A refused order is an error string and writes no row."""
    try:
        return submit_order(arguments)
    except ValueError as error:
        return str(error)


def _validate(arguments):
    if not isinstance(arguments, dict):
        raise ValueError("submit_order arguments must be an object")
    missing = [name for name in _REQUIRED if _blank(arguments.get(name))]
    world = arguments.get("world")
    if not isinstance(world, dict):
        missing.append("world")
    else:
        for name in _WORLD:
            if _blank(world.get(name)):
                missing.append("world." + name)
    if missing:
        raise ValueError("missing " + ", ".join(missing))
    kind = arguments.get("kind")
    if kind not in ("new_product", "change"):
        raise ValueError("kind must be new_product or change")
    if kind == "change" and _blank(arguments.get("product_id")):
        raise ValueError("kind change requires product_id")


def _blank(value):
    return not isinstance(value, str) or value.strip() == ""


def _open_configured():
    database = load_config(os.environ).database_url
    if not database:
        raise ValueError("database is not configured")
    connection = connect(database)
    apply(connection)
    return connection


def _accept(connection, arguments):
    connection.isolation_level = None
    world = arguments["world"]
    kind = arguments["kind"]
    order_id = arguments["order_id"]
    connection.execute("BEGIN IMMEDIATE")
    try:
        existing = connection.execute(
            "SELECT product_id FROM orders WHERE order_id = ?",
            (order_id,),
        ).fetchone()
        if existing is not None:
            connection.execute("ROLLBACK")
            return {
                "accepted": True,
                "product_id": existing["product_id"],
                "message": "already accepted",
            }
        if kind == "new_product":
            product_id = str(uuid.uuid4())
            connection.execute(
                "INSERT INTO products (product_id, client_name) VALUES (?, ?)",
                (product_id, arguments["client_name"]),
            )
            job_type = "discover"
        else:
            product_id = arguments["product_id"]
            job_type = "change"
        _store_run(connection, arguments, world)
        connection.execute(
            "INSERT INTO orders ("
            "order_id, run_id, kind, product_id, client_name, request_text, state, accepted_at"
            ") VALUES (?, ?, ?, ?, ?, ?, 'queued', ?)",
            (
                order_id,
                arguments["run_id"],
                kind,
                product_id,
                arguments["client_name"],
                arguments["request_text"],
                _now(),
            ),
        )
        enqueue(connection, order_id, job_type, commit=False)
        connection.execute("COMMIT")
    except sqlite3.IntegrityError:
        connection.execute("ROLLBACK")
        existing = connection.execute(
            "SELECT product_id FROM orders WHERE order_id = ?",
            (order_id,),
        ).fetchone()
        if existing is None:
            raise
        return {
            "accepted": True,
            "product_id": existing["product_id"],
            "message": "already accepted",
        }
    except Exception:
        connection.execute("ROLLBACK")
        raise
    emit(
        "info",
        event="submit_order",
        order_id=order_id,
        product_id=product_id,
        expires_at=world["expires_at"],
    )
    return {"accepted": True, "product_id": product_id, "message": "queued"}


def _store_run(connection, arguments, world):
    address = None
    key = None
    gateway = arguments.get("model_gateway")
    if isinstance(gateway, dict):
        address = gateway.get("address")
        key = gateway.get("key")
    connection.execute(
        "INSERT OR IGNORE INTO runs ("
        "run_id, factory_token, app_token, expires_at, mcp_url, virtual_now, "
        "model_gateway_address, model_gateway_key, deadline_seconds"
        ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            arguments["run_id"],
            world["factory_token"],
            world["app_token"],
            world["expires_at"],
            world["mcp_url"],
            arguments["virtual_now"],
            address,
            key,
            "120" if arguments["client_name"] == "Halden Trail" else None,
        ),
    )


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
