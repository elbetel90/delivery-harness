"""Append-only record of stage runs.

A row is inserted once. The module has no update and no delete.
commit is empty only when the stage failed before a commit.
"""

import os
from decimal import Decimal, InvalidOperation

from harness.config import load_config
from harness.migrate import apply, connect

FAILED_BEFORE_COMMIT = "failed before commit"

_FIELDS = (
    "product",
    "stage",
    "harness",
    "model",
    "tokens",
    "cost",
    "time",
    "outcome",
    "commit",
)


def append(product, stage, harness, model, tokens, cost, time, outcome, commit, connection=None):
    """Insert one stage run and return the nine stored fields."""
    stored = {
        "product": _text(product, "product"),
        "stage": _text(stage, "stage"),
        "harness": _text(harness, "harness"),
        "model": _text(model, "model"),
        "tokens": _tokens(tokens),
        "cost": _cost(cost),
        "time": _text(time, "time"),
        "outcome": _text(outcome, "outcome"),
        "commit": _commit(commit, outcome),
    }
    owned = connection is None
    if owned:
        connection = _open_configured()
    try:
        connection.execute(
            "INSERT INTO stage_runs ("
            "product_id, stage, harness, model, tokens, cost, time, outcome, \"commit\""
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                stored["product"],
                stored["stage"],
                stored["harness"],
                stored["model"],
                stored["tokens"],
                stored["cost"],
                stored["time"],
                stored["outcome"],
                stored["commit"],
            ),
        )
    finally:
        if owned:
            connection.close()
    return stored


def _text(value, name):
    if not isinstance(value, str) or value.strip() == "":
        raise ValueError("missing " + name)
    return value


def _tokens(value):
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("tokens must be an integer")
    if value < 0:
        raise ValueError("tokens must be an integer")
    return value


def _cost(value):
    if isinstance(value, bool) or isinstance(value, (float, int)):
        raise ValueError("cost must be a decimal")
    if isinstance(value, Decimal):
        number = value
    elif isinstance(value, str):
        try:
            number = Decimal(value)
        except InvalidOperation:
            raise ValueError("cost must be a decimal")
    else:
        raise ValueError("cost must be a decimal")
    if not number.is_finite() or number < 0:
        raise ValueError("cost must be a decimal")
    return format(number, "f")


def _commit(commit, outcome):
    if commit is None:
        if outcome != FAILED_BEFORE_COMMIT:
            raise ValueError("commit is required unless the stage failed before a commit")
        return None
    if not isinstance(commit, str) or commit.strip() == "":
        raise ValueError("missing commit")
    return commit


def _open_configured():
    database = load_config(os.environ).database_url
    if not database:
        raise ValueError("database is not configured")
    connection = connect(database)
    apply(connection)
    return connection
