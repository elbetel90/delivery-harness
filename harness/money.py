"""Approval links and money effects.

A repeated idempotency key inserts nothing. The first amount stays.
Amounts are decimal cents, never binary floats.
"""

import os
import sqlite3
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from harness.config import load_config
from harness.migrate import apply, connect

ALREADY_EXISTS = "already exists"
CREATED = "created"
_CENTS = Decimal("0.01")
_TOOLS = (
    "payments_refund",
    "payments_credit",
    "payments_exchange",
    "payments_replacement",
    "payments_label",
)
_DECISIONS = ("approved", "rejected")


def record_effect(idempotency_key, tool_name, amount, ticket, line, version, connection=None):
    """Insert the money row, or report that the key already exists."""
    key = _text(idempotency_key, "idempotency_key")
    if tool_name not in _TOOLS:
        raise ValueError("tool name must be a payments tool")
    stored = _amount(amount)
    ticket = _text(ticket, "ticket")
    line = _text(line, "line")
    version = _text(version, "version")
    owned = connection is None
    if owned:
        connection = _open_configured()
    try:
        return _insert_effect(connection, key, tool_name, stored, ticket, line, version)
    finally:
        if owned:
            connection.close()


def record_approval(
    approval_id,
    ticket_id,
    line_id,
    amount,
    policy_version,
    clauses,
    idempotency_key,
    event_id=None,
    decision=None,
    connection=None,
):
    """Insert the approval row, or report that its key already exists."""
    stored = _amount(amount)
    decision = _decision(decision)
    event_id = _optional(event_id, "event_id")
    owned = connection is None
    if owned:
        connection = _open_configured()
    try:
        return _insert_approval(
            connection,
            _text(approval_id, "approval_id"),
            _text(ticket_id, "ticket_id"),
            _text(line_id, "line_id"),
            stored,
            _text(policy_version, "policy_version"),
            _text(clauses, "clauses"),
            _text(idempotency_key, "idempotency_key"),
            event_id,
            decision,
        )
    finally:
        if owned:
            connection.close()


def record_decision(idempotency_key, decision, event_id, connection=None):
    """Store the first approval decision. A second call changes nothing."""
    key = _text(idempotency_key, "idempotency_key")
    decision = _decision(decision)
    if decision is None:
        raise ValueError("decision must be approved or rejected")
    event_id = _text(event_id, "event_id")
    owned = connection is None
    if owned:
        connection = _open_configured()
    try:
        return _decide(connection, key, decision, event_id)
    finally:
        if owned:
            connection.close()


def _decide(connection, key, decision, event_id):
    connection.isolation_level = None
    connection.execute("BEGIN IMMEDIATE")
    try:
        row = connection.execute(
            "SELECT amount, decision FROM approval_links WHERE idempotency_key = ?",
            (key,),
        ).fetchone()
        if row is None:
            raise ValueError("approval not found")
        if row["decision"] is not None:
            connection.execute("COMMIT")
            return {"result": ALREADY_EXISTS, "amount": row["amount"]}
        connection.execute(
            "UPDATE approval_links SET decision = ?, event_id = ? WHERE idempotency_key = ?",
            (decision, event_id, key),
        )
        connection.execute("COMMIT")
    except Exception:
        connection.execute("ROLLBACK")
        raise
    return {"result": CREATED, "amount": row["amount"]}


def _insert_effect(connection, key, tool_name, amount, ticket, line, version):
    connection.isolation_level = None
    connection.execute("BEGIN IMMEDIATE")
    try:
        existing = connection.execute(
            "SELECT amount FROM money_effects WHERE idempotency_key = ?",
            (key,),
        ).fetchone()
        if existing is not None:
            connection.execute("COMMIT")
            return {"result": ALREADY_EXISTS, "amount": existing["amount"]}
        connection.execute(
            "INSERT INTO money_effects ("
            "idempotency_key, tool_name, amount, ticket, line, version"
            ") VALUES (?, ?, ?, ?, ?, ?)",
            (key, tool_name, amount, ticket, line, version),
        )
        connection.execute("COMMIT")
    except sqlite3.IntegrityError:
        connection.execute("ROLLBACK")
        existing = connection.execute(
            "SELECT amount FROM money_effects WHERE idempotency_key = ?",
            (key,),
        ).fetchone()
        return {"result": ALREADY_EXISTS, "amount": existing["amount"]}
    except Exception:
        connection.execute("ROLLBACK")
        raise
    return {"result": CREATED, "amount": amount}


def _insert_approval(
    connection,
    approval_id,
    ticket_id,
    line_id,
    amount,
    policy_version,
    clauses,
    key,
    event_id,
    decision,
):
    connection.isolation_level = None
    connection.execute("BEGIN IMMEDIATE")
    try:
        existing = connection.execute(
            "SELECT amount FROM approval_links WHERE idempotency_key = ?",
            (key,),
        ).fetchone()
        if existing is not None:
            connection.execute("COMMIT")
            return {"result": ALREADY_EXISTS, "amount": existing["amount"]}
        connection.execute(
            "INSERT INTO approval_links ("
            "approval_id, ticket_id, line_id, amount, policy_version, clauses, "
            "idempotency_key, event_id, decision"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                approval_id,
                ticket_id,
                line_id,
                amount,
                policy_version,
                clauses,
                key,
                event_id,
                decision,
            ),
        )
        connection.execute("COMMIT")
    except sqlite3.IntegrityError:
        connection.execute("ROLLBACK")
        existing = connection.execute(
            "SELECT amount FROM approval_links WHERE idempotency_key = ?",
            (key,),
        ).fetchone()
        return {"result": ALREADY_EXISTS, "amount": existing["amount"]}
    except Exception:
        connection.execute("ROLLBACK")
        raise
    return {"result": CREATED, "amount": amount}


def _amount(value):
    if isinstance(value, bool) or isinstance(value, (float, int)):
        raise ValueError("amount must be a decimal")
    if isinstance(value, Decimal):
        number = value
    elif isinstance(value, str):
        try:
            number = Decimal(value)
        except InvalidOperation:
            raise ValueError("amount must be a decimal")
    else:
        raise ValueError("amount must be a decimal")
    if not number.is_finite() or number < 0:
        raise ValueError("amount must be a decimal")
    cents = number.quantize(_CENTS, rounding=ROUND_HALF_UP)
    return format(cents, "f")


def _decision(value):
    if value is None:
        return None
    if value not in _DECISIONS:
        raise ValueError("decision must be approved or rejected")
    return value


def _optional(value, name):
    if value is None:
        return None
    return _text(value, name)


def _text(value, name):
    if not isinstance(value, str) or value.strip() == "":
        raise ValueError("missing " + name)
    return value


def _open_configured():
    database = load_config(os.environ).database_url
    if not database:
        raise ValueError("database is not configured")
    connection = connect(database)
    apply(connection)
    return connection
