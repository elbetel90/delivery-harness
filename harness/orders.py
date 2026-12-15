"""Order state machine.

States move one step forward. Any step before live may go to failed.
A failed order keeps its order_id and can return to building.
live has no exit. The note is shown by order_status, so tokens are
removed before the write. Budget figures on the run are left unset
for a later task.
"""

import os

from harness.config import load_config
from harness.migrate import apply, connect

NOT_FOUND = "order not found"
ILLEGAL = "illegal transition"

STATES = (
    "queued",
    "discovering",
    "building",
    "testing",
    "deploying",
    "live",
    "failed",
)

# Adjacent steps from section 5.2. A skip or a step backward is refused.
FORWARD = (
    ("queued", "discovering"),
    ("discovering", "building"),
    ("building", "testing"),
    ("testing", "deploying"),
    ("deploying", "live"),
)

# failed means the order never became releasable, so live is not a source.
FAIL_FROM = ("queued", "discovering", "building", "testing", "deploying")

# Retry keeps the order_id Sim Hours issued. Other exits from failed stay closed.
RETRY = (("failed", "building"),)

# Superseded fallback, kept so the mold can still show what we would have shipped.
B34_DEFAULT = {
    "question_id": "B34",
    "statement": (
        "Allowed states move forward only. failed has no exit. "
        "A new attempt is a new order_id."
    ),
    "reason": "The contract does not say whether failed can return to building.",
    "is_default": True,
}

# Answered: order_status is our report. The shift starts at mark_build_complete.
B34 = {
    "question_id": "B34",
    "statement": (
        "The same order_id can return from failed to building. "
        "A retry does not get a new order_id."
    ),
    "reason": (
        "Sim Hours only polls order_status. "
        "The shift starts when mark_build_complete is called."
    ),
    "is_default": False,
}


def transition(order, to_state, stage, note, connection=None):
    """Write the new state, or raise ValueError and leave the row unchanged."""
    if not isinstance(order, str) or order.strip() == "":
        raise ValueError("missing order")
    owned = connection is None
    if owned:
        connection = _open_configured()
    try:
        return _apply(connection, order, to_state, stage, note)
    finally:
        if owned:
            connection.close()


def _apply(connection, order, to_state, stage, note):
    row = connection.execute(
        "SELECT state, run_id, stage, note FROM orders WHERE order_id = ?",
        (order,),
    ).fetchone()
    if row is None:
        raise ValueError(NOT_FOUND)
    if not _legal(row["state"], to_state):
        raise ValueError(ILLEGAL)
    stored_stage = _stage(stage)
    stored_note = _strip_note(connection, row["run_id"], note)
    cursor = connection.execute(
        "UPDATE orders SET state = ?, stage = ?, note = ? "
        "WHERE order_id = ? AND state = ?",
        (to_state, stored_stage, stored_note, order, row["state"]),
    )
    if cursor.rowcount != 1:
        raise ValueError(ILLEGAL)
    return {"state": to_state, "stage": stored_stage, "note": stored_note}


def _legal(src, dst):
    if not isinstance(dst, str):
        return False
    if (src, dst) in FORWARD or (src, dst) in RETRY:
        return True
    return dst == "failed" and src in FAIL_FROM


def _stage(stage):
    if stage is None:
        return None
    if not isinstance(stage, str):
        raise ValueError("stage must be a string")
    if stage.strip() == "":
        return None
    return stage


def _strip_note(connection, run_id, note):
    if note is None:
        return None
    if not isinstance(note, str):
        raise ValueError("note must be a string")
    for secret in _secrets(connection, run_id):
        if secret:
            note = note.replace(secret, "")
    if note.strip() == "":
        return None
    return note


def _secrets(connection, run_id):
    if not run_id:
        return ()
    row = connection.execute(
        "SELECT factory_token, app_token, model_gateway_key FROM runs WHERE run_id = ?",
        (run_id,),
    ).fetchone()
    if row is None:
        return ()
    return (row["factory_token"], row["app_token"], row["model_gateway_key"])


def _open_configured():
    database = load_config(os.environ).database_url
    if not database:
        raise ValueError("database is not configured")
    connection = connect(database)
    apply(connection)
    return connection
