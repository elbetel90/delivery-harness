"""Append-only log of ask_person attempts.

Sequence is counted per order. The 60-question cap is a later task.
Question text is grading evidence and is not written to the log.
"""

import os
import time

from harness.config import load_config
from harness.migrate import apply, connect


def record(order_id, persona_id, question, answer, connection=None, asked_at=None):
    """Append one attempt and return it with its sequence number."""
    stored = {
        "order_id": _text(order_id, "order_id"),
        "persona_id": _text(persona_id, "persona_id"),
        "question": _text(question, "question"),
        "answer": _answer(answer),
        "asked_at": _text(asked_at, "asked_at") if asked_at is not None else _now(),
    }
    owned = connection is None
    if owned:
        connection = _open_configured()
    try:
        stored["sequence"] = _insert(connection, stored)
    finally:
        if owned:
            connection.close()
    return stored


def list_questions(order_id, connection=None):
    """Return attempts for one order, oldest sequence first."""
    _text(order_id, "order_id")
    owned = connection is None
    if owned:
        connection = _open_configured()
    try:
        rows = connection.execute(
            "SELECT order_id, persona, question, answer, asked_at, sequence "
            "FROM questions WHERE order_id = ? ORDER BY sequence",
            (order_id,),
        ).fetchall()
    finally:
        if owned:
            connection.close()
    return [_row(row) for row in rows]


def count(order_id, connection=None):
    """Return how many attempts are stored for this order."""
    return len(list_questions(order_id, connection))


def _insert(connection, stored):
    connection.isolation_level = None
    connection.execute("BEGIN IMMEDIATE")
    try:
        current = connection.execute(
            "SELECT COALESCE(MAX(sequence), 0) AS n FROM questions WHERE order_id = ?",
            (stored["order_id"],),
        ).fetchone()
        sequence = current["n"] + 1
        connection.execute(
            "INSERT INTO questions ("
            "order_id, persona, question, answer, asked_at, sequence"
            ") VALUES (?, ?, ?, ?, ?, ?)",
            (
                stored["order_id"],
                stored["persona_id"],
                stored["question"],
                stored["answer"],
                stored["asked_at"],
                sequence,
            ),
        )
        connection.execute("COMMIT")
    except Exception:
        connection.execute("ROLLBACK")
        raise
    return sequence


def _row(row):
    return {
        "order_id": row["order_id"],
        "persona_id": row["persona"],
        "question": row["question"],
        "answer": row["answer"],
        "asked_at": row["asked_at"],
        "sequence": row["sequence"],
    }


def _answer(value):
    if not isinstance(value, str):
        raise ValueError("answer must be a string")
    return value


def _text(value, name):
    if not isinstance(value, str) or value.strip() == "":
        raise ValueError("missing " + name)
    return value


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _open_configured():
    database = load_config(os.environ).database_url
    if not database:
        raise ValueError("database is not configured")
    connection = connect(database)
    apply(connection)
    return connection
