"""A dead token stops the next mutating world call. There is no refresh.

During a build, expires_at is compared to wall time. The build has no
virtual pace. Once the shift has started, the order is live and expires_at
is compared to that run's virtual_now. This comparison is the default.
"""

from harness.orders import FAIL_FROM, transition

NOTE = "token expired"


def practice_refund(client, connection, order_id, arguments, now):
    """Call payments_refund on the practice copy, or fail the order first."""
    row = connection.execute(
        "SELECT orders.state AS state, runs.expires_at AS expires_at, "
        "runs.virtual_now AS virtual_now "
        "FROM orders JOIN runs ON runs.run_id = orders.run_id "
        "WHERE orders.order_id = ?",
        (order_id,),
    ).fetchone()
    if row is None:
        raise ValueError("order not found")
    clock = row["virtual_now"] if row["state"] == "live" else now
    if _past(row["expires_at"], clock):
        _stop(connection, order_id, row["state"])
        return {"called": False}
    client.call("payments_refund", arguments if isinstance(arguments, dict) else {}, "factory")
    return {"called": True}


def _stop(connection, order_id, state):
    if state in FAIL_FROM:
        transition(order_id, "failed", None, NOTE, connection)
    else:
        connection.execute(
            "UPDATE orders SET note = ? WHERE order_id = ?",
            (NOTE, order_id),
        )
    if connection.isolation_level is not None:
        connection.commit()


def _past(expires_at, clock):
    expires = _stamp(expires_at)
    current = _stamp(clock)
    if expires is None or current is None:
        return False
    return expires <= current


def _stamp(value):
    if not isinstance(value, str) or value.strip() == "":
        return None
    return value.strip().replace("Z", "")
