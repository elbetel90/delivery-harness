"""Read-only cost totals. These are not a new front-door tool.

Sums are provider cost already stored on the ledger or on a delivery.
"""

from decimal import Decimal


def cost_by_stage(connection, product_id):
    """Sum ledger cost for each stage name of one product."""
    rows = connection.execute(
        "SELECT stage, cost FROM stage_runs WHERE product_id = ?",
        (product_id,),
    ).fetchall()
    return _grouped(rows, "stage")


def cost_by_release(connection, product_id, commit_sha):
    """Sum ledger cost for stages whose commit is this release."""
    rows = connection.execute(
        "SELECT cost FROM stage_runs WHERE product_id = ? AND \"commit\" = ?",
        (product_id, commit_sha),
    ).fetchall()
    return _sum(row["cost"] for row in rows)


def cost_for_request(connection, request_id):
    """Sum model cost recorded against one delivery request."""
    rows = connection.execute(
        "SELECT model_cost FROM deliveries WHERE request_id = ?",
        (request_id,),
    ).fetchall()
    return _sum(row["model_cost"] for row in rows)


def _grouped(rows, key):
    totals = {}
    for row in rows:
        name = row[key]
        totals[name] = totals.get(name, Decimal("0")) + _decimal(row["cost"])
    return {name: format(total, "f") for name, total in totals.items()}


def _sum(values):
    total = Decimal("0")
    for value in values:
        total += _decimal(value)
    return format(total, "f")


def _decimal(value):
    if value is None or value == "":
        return Decimal("0")
    return Decimal(value)
