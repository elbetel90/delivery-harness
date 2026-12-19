"""Deliver to the version pinned when the row was reserved.

The reservation commits before the HTTP call, so concurrent deliveries are
not stuck behind one write lock. A duplicate request id waits for that row
instead of calling the app again. The call goes to 127.0.0.1 and carries
the app token, never the factory token.
"""

import json
import sqlite3
import threading
import time

from harness.front_door.deliver import (
    _MISSED,
    _checked_body,
    _payload_text,
    _validate,
    budget_seconds,
)
from harness.log import emit
from harness.runtime.health import _post
from harness.runtime.hold import HELD_SUMMARY, change_in_progress, held_body

LIMIT = 8
_NO_LIVE = "no live version"


class ReleaseProxy:
    def __init__(self, supervisor, limit=LIMIT):
        self.supervisor = supervisor
        self._slots = threading.BoundedSemaphore(limit)
        self._lock = threading.Lock()
        self._waiters = {}

    def deliver(self, arguments, connection, hold=True):
        """Reserve, call the pinned port once, and store that result.

        hold=False is for the harness's own smoke delivery, which must reach the app.
        """
        _validate(arguments)
        started = time.time()
        connection.execute("PRAGMA busy_timeout = 5000")
        role, version, stored = _reserve(connection, arguments, hold)
        if role == "missing":
            return {
                "request_id": arguments["request_id"],
                "status": "rejected",
                "summary": _NO_LIVE,
            }
        if role in ("done", "held"):
            return stored
        if role == "wait":
            return self._wait(connection, arguments, started)
        return self._own(connection, arguments, version, started)

    def _own(self, connection, arguments, version, started):
        product_id = arguments["product_id"]
        budget = budget_seconds(connection, product_id)
        remaining = budget - (time.time() - started)
        if remaining <= 0:
            return self._store_miss(connection, arguments, version, started)
        acquired = self._slots.acquire(timeout=remaining)
        if not acquired:
            return self._store_miss(connection, arguments, version, started)
        try:
            queued = time.time() - started
            remaining = budget - queued
            if remaining <= 0:
                return self._store_miss(connection, arguments, version, started)
            return self._call(connection, arguments, version, remaining, started, queued)
        finally:
            self._slots.release()

    def _call(self, connection, arguments, version, timeout, started=None, queued=0.0):
        product_id = arguments["product_id"]
        request_id = arguments["request_id"]
        port = _port(connection, product_id, version)
        forward = {
            "kind": arguments["kind"],
            "virtual_now": arguments["virtual_now"],
            "payload": arguments["payload"],
            "request_id": request_id,
        }
        headers = {}
        token = None
        if self.supervisor is not None:
            token = self.supervisor.token_of(product_id, version)
        if not isinstance(token, str) or token.strip() == "":
            token = app_token_for(connection, product_id)
        if isinstance(token, str) and token.strip() != "":
            headers["Authorization"] = "Bearer " + token
        try:
            parsed = _post(
                "http://127.0.0.1:%s/deliver" % port,
                forward,
                headers,
                timeout,
            )
            if not isinstance(parsed, dict):
                raise ValueError("status must be handled, deferred, or rejected")
            parsed["served_by_version"] = version
            body = _checked_body(request_id, parsed)
            error = None
        except Exception:
            body = _missed_body(request_id, version)
            error = _MISSED
        latency = _elapsed_ms(started)
        self._persist(connection, product_id, request_id, body, error, latency)
        emit(
            "info",
            event="deliver",
            product_id=product_id,
            request_id=request_id,
            version=version,
            outcome=body.get("status"),
            summary=body.get("summary"),
            latency_ms=latency,
            queued_ms=int(queued * 1000),
            error_class=error,
        )
        return body

    def _store_miss(self, connection, arguments, version, started=None):
        body = _missed_body(arguments["request_id"], version)
        latency = _elapsed_ms(started)
        self._persist(
            connection,
            arguments["product_id"],
            arguments["request_id"],
            body,
            _MISSED,
            latency,
        )
        emit("warning", event="deliver_missed", product_id=arguments["product_id"],
             request_id=arguments["request_id"], latency_ms=latency)
        return body

    def _wait(self, connection, arguments, started):
        product_id = arguments["product_id"]
        request_id = arguments["request_id"]
        event = self._event((product_id, request_id))
        budget = budget_seconds(connection, product_id)
        deadline = started + budget
        while True:
            stored = _finished(connection, product_id, request_id)
            if stored is not None:
                return stored
            remaining = deadline - time.time()
            if remaining <= 0:
                return _missed_body(request_id, None)
            event.wait(min(0.05, remaining))

    def _persist(self, connection, product_id, request_id, body, error, latency=None):
        connection.execute("PRAGMA busy_timeout = 5000")
        connection.isolation_level = None
        connection.execute("BEGIN IMMEDIATE")
        try:
            connection.execute(
                "UPDATE deliveries SET status = ?, summary = ?, served_by_version = ?, "
                "first_result = ?, error = ?, latency = ?, flight = 'done' "
                "WHERE product_id = ? AND request_id = ? AND status IS NULL",
                (
                    body["status"],
                    body.get("summary"),
                    body.get("served_by_version"),
                    json.dumps(body, sort_keys=True, separators=(",", ":")),
                    error,
                    latency,
                    product_id,
                    request_id,
                ),
            )
            connection.execute("COMMIT")
        except Exception:
            connection.execute("ROLLBACK")
            raise
        self._notify((product_id, request_id))

    def _event(self, key):
        with self._lock:
            event = self._waiters.get(key)
            if event is None:
                event = threading.Event()
                self._waiters[key] = event
            return event

    def _notify(self, key):
        with self._lock:
            event = self._waiters.get(key)
        if event is not None:
            event.set()


def app_token_for(connection, product_id):
    """The app token of the product's latest run. Never the factory token."""
    row = connection.execute(
        "SELECT runs.app_token FROM orders JOIN runs ON runs.run_id = orders.run_id "
        "WHERE orders.product_id = ? ORDER BY orders.accepted_at DESC LIMIT 1",
        (product_id,),
    ).fetchone()
    if row is None:
        return None
    return row["app_token"]


def in_flight_count(connection, product_id, version):
    row = connection.execute(
        "SELECT COUNT(*) AS n FROM deliveries "
        "WHERE product_id = ? AND served_by_version = ? AND flight = ?",
        (product_id, version, "in_flight"),
    ).fetchone()
    return row["n"]


def _reserve(connection, arguments, hold=True):
    product_id = arguments["product_id"]
    request_id = arguments["request_id"]
    connection.isolation_level = None
    connection.execute("BEGIN IMMEDIATE")
    try:
        pointer = connection.execute(
            "SELECT live_version_id FROM live_pointers WHERE product_id = ?",
            (product_id,),
        ).fetchone()
        if pointer is None or not pointer["live_version_id"]:
            connection.execute("ROLLBACK")
            existing = connection.execute(
                "SELECT status, first_result FROM deliveries "
                "WHERE product_id = ? AND request_id = ?",
                (product_id, request_id),
            ).fetchone()
            if existing is not None and existing["status"]:
                return ("done", None, json.loads(existing["first_result"]))
            return ("missing", None, None)
        version = pointer["live_version_id"]
        existing = connection.execute(
            "SELECT status, first_result FROM deliveries "
            "WHERE product_id = ? AND request_id = ?",
            (product_id, request_id),
        ).fetchone()
        if existing is not None and existing["status"]:
            connection.execute("ROLLBACK")
            return ("done", None, json.loads(existing["first_result"]))
        if existing is not None:
            connection.execute("ROLLBACK")
            return ("wait", None, None)
        if hold and arguments["kind"] == "ticket.created" and change_in_progress(connection, product_id):
            body = held_body(request_id)
            connection.execute(
                "INSERT INTO deliveries ("
                "product_id, request_id, kind, virtual_now, payload, status, summary, "
                "first_result, flight"
                ") VALUES (?, ?, ?, ?, ?, 'deferred', ?, ?, 'held')",
                (product_id, request_id, arguments["kind"], arguments["virtual_now"],
                 _payload_text(arguments["payload"]), HELD_SUMMARY,
                 json.dumps(body, sort_keys=True, separators=(",", ":"))),
            )
            connection.execute("COMMIT")
            emit("info", event="deliver_held", product_id=product_id, request_id=request_id)
            return ("held", None, body)
        try:
            connection.execute(
                "INSERT INTO deliveries ("
                "product_id, request_id, kind, virtual_now, payload, "
                "served_by_version, flight"
                ") VALUES (?, ?, ?, ?, ?, ?, 'in_flight')",
                (
                    product_id,
                    request_id,
                    arguments["kind"],
                    arguments["virtual_now"],
                    _payload_text(arguments["payload"]),
                    version,
                ),
            )
        except sqlite3.IntegrityError:
            connection.execute("ROLLBACK")
            return ("wait", None, None)
        connection.execute("COMMIT")
    except Exception:
        connection.execute("ROLLBACK")
        raise
    return ("own", version, None)


def _port(connection, product_id, version):
    row = connection.execute(
        "SELECT port FROM releases WHERE product_id = ? AND version = ?",
        (product_id, version),
    ).fetchone()
    if row is None or row["port"] is None:
        raise ValueError("release has no port")
    return int(row["port"])


def _finished(connection, product_id, request_id):
    row = connection.execute(
        "SELECT status, first_result FROM deliveries "
        "WHERE product_id = ? AND request_id = ?",
        (product_id, request_id),
    ).fetchone()
    if row is None or not row["status"] or not row["first_result"]:
        return None
    return json.loads(row["first_result"])


def _missed_body(request_id, version):
    body = {
        "request_id": request_id,
        "status": "rejected",
        "summary": _MISSED,
    }
    if version is not None:
        body["served_by_version"] = version
    return body


def _elapsed_ms(started):
    """Milliseconds since the delivery reached the harness, or None when unknown."""
    if started is None:
        return None
    return int((time.time() - started) * 1000)
