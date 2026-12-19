"""Append-only gate verdicts. Builder connections cannot insert."""

import json
import time


def record(connection, order_id, passed, failing_ids, elapsed_ms):
    """Insert one verdict. The writer bit is on only for this statement."""
    if not isinstance(order_id, str) or order_id.strip() == "":
        raise ValueError("missing order")
    if not isinstance(elapsed_ms, int) or elapsed_ms < 0:
        raise ValueError("time must be a whole number of milliseconds")
    failing = [_check_id(item) for item in failing_ids]
    connection.create_function("gate_writer", 0, lambda: 1)
    try:
        connection.execute(
            "INSERT INTO gate_results ("
            'order_id, "pass", failing_ids, elapsed_ms, recorded_at'
            ") VALUES (?, ?, ?, ?, ?)",
            (
                order_id,
                1 if passed else 0,
                json.dumps(failing),
                elapsed_ms,
                _stamp(),
            ),
        )
    finally:
        connection.create_function("gate_writer", 0, lambda: 0)


def _check_id(item):
    if not isinstance(item, str) or item.strip() == "":
        raise ValueError("failing id must be a string")
    return item


def _stamp():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
