"""Store the first deliver result and return it for the same request id.

The row is reserved before the downstream call. A second call does not call
downstream again. The payload is stored and is not written to the log.
"""

import json
import logging
import os
import threading

from harness.config import load_config
from harness.log import emit
from harness.migrate import apply, connect

logger = logging.getLogger("harness.front_door")

_STATUSES = ("handled", "deferred", "rejected")
_REQUIRED = ("product_id", "request_id", "kind", "virtual_now")
_HALDEN = "Halden Trail"
_DEFAULT_SECONDS = 60
_HALDEN_SECONDS = 120
_MISSED = "deadline missed"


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


_PROXY = {}


def _live_proxy():
    """One proxy per process. The app token comes from the run row."""
    proxy = _PROXY.get("proxy")
    if proxy is None:
        from harness.runtime.proxy import ReleaseProxy

        proxy = ReleaseProxy(None)
        _PROXY["proxy"] = proxy
    return proxy


def deliver_live(arguments):
    """Reserve the request id, call the product's live version, store the answer."""
    _validate(arguments)
    connection = _open_configured()
    try:
        return _live_proxy().deliver(arguments, connection)
    finally:
        connection.close()


def deliver_tool(arguments):
    """Tool adapter. A refused delivery is status rejected and writes no row."""
    try:
        return deliver_live(arguments)
    except ValueError as error:
        logger.error("deliver refused: %s", error)
        body = {"status": "rejected", "summary": str(error)}
        if isinstance(arguments, dict):
            request_id = arguments.get("request_id")
            if isinstance(request_id, str) and request_id.strip() != "":
                body["request_id"] = request_id
        return body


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
        result = _one_attempt(arguments, downstream, budget_seconds(connection, product_id))
        if result is None:
            body = _present(
                {
                    "request_id": request_id,
                    "status": "rejected",
                    "summary": _MISSED,
                }
            )
            error = _MISSED
        else:
            body = _checked_body(request_id, result)
            error = None
        connection.execute(
            "UPDATE deliveries SET status = ?, summary = ?, served_by_version = ?, "
            "first_result = ?, error = ? "
            "WHERE product_id = ? AND request_id = ? AND status IS NULL",
            (
                body["status"],
                body.get("summary"),
                body.get("served_by_version"),
                json.dumps(body, sort_keys=True, separators=(",", ":")),
                error,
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
        version=body.get("served_by_version"),
        outcome=body.get("status"),
        error_class=error,
        retry_count=0,
        latency=None,
        model_calls=0,
    )
    return body


def budget_seconds(connection, product_id):
    """Deadline for this product's run. Halden Trail is 120; anything else is 60."""
    row = connection.execute(
        "SELECT runs.deadline_seconds, runs.scenario_identity, orders.client_name "
        "FROM orders LEFT JOIN runs ON runs.run_id = orders.run_id "
        "WHERE orders.product_id = ? "
        "ORDER BY orders.accepted_at DESC LIMIT 1",
        (product_id,),
    ).fetchone()
    if row is None:
        return _DEFAULT_SECONDS
    if row["deadline_seconds"]:
        return float(row["deadline_seconds"])
    if row["scenario_identity"] == _HALDEN or row["client_name"] == _HALDEN:
        return _HALDEN_SECONDS
    return _DEFAULT_SECONDS


def _one_attempt(arguments, downstream, seconds):
    """Call downstream once. A late return is abandoned and not retried."""
    box = {}

    def run():
        try:
            box["result"] = downstream(arguments)
        except Exception as error:
            box["error"] = error
        box["done"] = True

    thread = threading.Thread(target=run)
    thread.daemon = True
    thread.start()
    thread.join(seconds)
    if not box.get("done"):
        return None
    if "error" in box:
        raise box["error"]
    return box.get("result")


def _lookup(connection, product_id, request_id):
    return connection.execute(
        "SELECT status, first_result FROM deliveries "
        "WHERE product_id = ? AND request_id = ?",
        (product_id, request_id),
    ).fetchone()


def _checked_body(request_id, result):
    if not isinstance(result, dict) or result.get("status") not in _STATUSES:
        raise ValueError("status must be handled, deferred, or rejected")
    return _present(
        {
            "request_id": request_id,
            "status": result["status"],
            "served_by_version": result.get("served_by_version"),
            "summary": result.get("summary"),
        }
    )


def _present(body):
    cleaned = {}
    for key, value in body.items():
        if value is not None:
            cleaned[key] = value
    return cleaned


def _payload_text(payload):
    if isinstance(payload, str):
        return payload
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def product_for_webhook(product_id=None, run_id=None):
    """The product a world event belongs to: named, the run's product, or the one live product."""
    if _blank(product_id) is False:
        return product_id
    connection = _open_configured()
    try:
        if not _blank(run_id):
            row = connection.execute(
                "SELECT product_id FROM orders WHERE run_id = ? "
                "ORDER BY accepted_at DESC LIMIT 1",
                (run_id,),
            ).fetchone()
            if row is not None:
                return row["product_id"]
        # A world event with no product or run names the product of the latest
        # run: earlier runs' products stay live, and Sim Hours does not promise
        # to name either field.
        row = connection.execute(
            "SELECT live_pointers.product_id FROM live_pointers "
            "JOIN orders ON orders.product_id = live_pointers.product_id "
            "WHERE live_pointers.live_version_id IS NOT NULL "
            "ORDER BY orders.accepted_at DESC, orders.rowid DESC LIMIT 1"
        ).fetchone()
        if row is not None:
            return row["product_id"]
        rows = connection.execute(
            "SELECT live_pointers.product_id FROM live_pointers "
            "WHERE live_pointers.live_version_id IS NOT NULL"
        ).fetchall()
        if len(rows) == 1:
            return rows[0]["product_id"]
        return None
    finally:
        connection.close()
