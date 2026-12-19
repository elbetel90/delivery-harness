"""Hold new tickets while a change order is being built, then send them to the new version.

A ticket opened after a change order must follow the change, but the new
version takes a minute or more to build. A ticket.created delivery that
arrives while the product has a change order in progress is answered
deferred at once and kept; when the change goes live (or fails) the worker
sends every kept delivery to the version that is live then. A change order
older than HOLD_SECONDS no longer holds anything, so a stuck change cannot
keep tickets waiting.
"""

import calendar
import json
import time

from harness.log import emit
from harness.runtime.health import _post

HOLD_SECONDS = 8 * 60
HELD_SUMMARY = "held for the change order"
_BUSY = ("queued", "discovering", "building", "testing", "deploying")


def change_in_progress(connection, product_id, now=None):
    """True while a change order for the product is building and still young."""
    rows = connection.execute(
        "SELECT accepted_at FROM orders WHERE product_id = ? AND kind = 'change' AND state IN (%s)"
        % ",".join("?" * len(_BUSY)),
        (product_id,) + _BUSY,
    ).fetchall()
    now = time.time() if now is None else now
    for row in rows:
        accepted = _seconds(row["accepted_at"])
        if accepted is None or now - accepted <= HOLD_SECONDS:
            return True
    return False


def held_body(request_id):
    return {"request_id": request_id, "status": "deferred", "summary": HELD_SUMMARY}


def release_held(connection, proxy, product_id, version=None):
    """Send every held delivery to the live version; return how many were sent."""
    if version is None:
        pointer = connection.execute(
            "SELECT live_version_id FROM live_pointers WHERE product_id = ?", (product_id,)
        ).fetchone()
        version = pointer["live_version_id"] if pointer is not None else None
    if not version:
        return 0
    rows = connection.execute(
        "SELECT request_id, kind, virtual_now, payload FROM deliveries "
        "WHERE product_id = ? AND flight = 'held' ORDER BY id",
        (product_id,),
    ).fetchall()
    sent = 0
    for row in rows:
        summary, error = _send(connection, proxy, product_id, version, row)
        connection.execute(
            "UPDATE deliveries SET flight = 'released', served_by_version = ?, summary = ?, error = ? "
            "WHERE product_id = ? AND request_id = ? AND flight = 'held'",
            (version, summary, error, product_id, row["request_id"]),
        )
        connection.commit()
        emit("info", event="held_released", product_id=product_id, request_id=row["request_id"],
             version=version, summary=summary, error_class=error)
        sent += 1
    return sent


def _send(connection, proxy, product_id, version, row):
    from harness.runtime.proxy import _port, app_token_for

    forward = {
        "kind": row["kind"],
        "virtual_now": row["virtual_now"],
        "payload": _payload(row["payload"]),
        "request_id": row["request_id"],
    }
    token = None
    if proxy is not None and getattr(proxy, "supervisor", None) is not None:
        token = proxy.supervisor.token_of(product_id, version)
    if not isinstance(token, str) or not token.strip():
        token = app_token_for(connection, product_id)
    headers = {"Authorization": "Bearer " + token} if isinstance(token, str) and token.strip() else {}
    try:
        port = _port(connection, product_id, version)
        body = _post("http://127.0.0.1:%s/deliver" % port, forward, headers, 120)
        summary = body.get("summary") if isinstance(body, dict) else None
        return "%s, then %s" % (HELD_SUMMARY, summary or "answered"), None
    except Exception as exc:
        return HELD_SUMMARY + ", then not delivered", type(exc).__name__


def _payload(text):
    try:
        return json.loads(text) if isinstance(text, str) else (text or {})
    except ValueError:
        return {}


def _seconds(stamp):
    try:
        return calendar.timegm(time.strptime(str(stamp), "%Y-%m-%dT%H:%M:%SZ"))
    except (TypeError, ValueError):
        return None
