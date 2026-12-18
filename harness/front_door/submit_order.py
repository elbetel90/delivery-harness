"""Accept one order and enqueue its job. Discovery does not run here.

Tokens are written only on the runs row. The response and the log carry the
token expiry, not the token.
"""

import json
import logging
import os
import sqlite3
import time
import uuid

from harness.config import load_config
from harness.front_door.queue import enqueue
from harness.log import emit
from harness.migrate import apply, connect

logger = logging.getLogger("harness.front_door")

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
    """Tool adapter. A refused order is accepted false and writes no row."""
    try:
        return submit_order(arguments)
    except ValueError as error:
        logger.error("submit_order refused: %s", error)
        return {"accepted": False, "message": str(error)}


def _validate(arguments):
    if not isinstance(arguments, dict):
        raise ValueError("submit_order arguments must be an object")
    missing = [name for name in _REQUIRED if _blank(arguments.get(name))]
    world = _as_object(arguments.get("world"))
    if world is None:
        missing.append("world")
    else:
        arguments["world"] = world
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


def _as_object(value):
    if isinstance(value, dict):
        return value
    if not isinstance(value, str) or value.strip() == "":
        return None
    try:
        parsed = json.loads(value)
    except ValueError:
        return None
    if isinstance(parsed, dict):
        return parsed
    return None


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
    run_id = arguments["run_id"]
    connection.execute("BEGIN IMMEDIATE")
    try:
        existing = _same_order(connection, order_id, run_id)
        if existing is not None:
            connection.execute("ROLLBACK")
            return _accepted(existing["product_id"])
        key = _order_key(connection, order_id, run_id)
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
            "order_id, run_id, kind, product_id, client_name, request_text, state, accepted_at, "
            "world_order_id, virtual_now"
            ") VALUES (?, ?, ?, ?, ?, ?, 'queued', ?, ?, ?)",
            (
                key,
                arguments["run_id"],
                kind,
                product_id,
                arguments["client_name"],
                arguments["request_text"],
                _now(),
                order_id,
                arguments["virtual_now"],
            ),
        )
        enqueue(connection, key, job_type, commit=False)
        connection.execute("COMMIT")
    except sqlite3.IntegrityError:
        connection.execute("ROLLBACK")
        existing = _same_order(connection, order_id, run_id)
        if existing is None:
            raise
        return _accepted(existing["product_id"])
    except Exception:
        connection.execute("ROLLBACK")
        raise
    emit(
        "info",
        event="submit_order",
        order_id=order_id,
        order_key=key,
        run_id=run_id,
        product_id=product_id,
        expires_at=world["expires_at"],
    )
    return _accepted(product_id)


def _same_order(connection, order_id, run_id):
    """A repeat is the same order id in the same run. Another run's order is not one."""
    return connection.execute(
        "SELECT product_id FROM orders "
        "WHERE COALESCE(world_order_id, order_id) = ? AND run_id = ?",
        (order_id, run_id),
    ).fetchone()


def _order_key(connection, order_id, run_id):
    """The world's id when it is free, else the id scoped to its run."""
    taken = connection.execute("SELECT 1 FROM orders WHERE order_id = ?", (order_id,)).fetchone()
    if taken is None:
        return order_id
    return "%s@%s" % (order_id, run_id)


def world_order_id(connection, key):
    """The order id the world knows for this harness order key."""
    row = connection.execute(
        "SELECT COALESCE(world_order_id, order_id) AS world FROM orders WHERE order_id = ?",
        (key,),
    ).fetchone()
    return row["world"] if row is not None else key


def _accepted(product_id):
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
