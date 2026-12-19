"""Stop a model call when the run's budget cannot pay for it.

RUN_BUDGET is the operator's cap, in the same units as ledger cost.
There is no default number. A model call with the variable unset does not start.
A delivery that does not call a model does not read this cap.
"""

import os
from decimal import Decimal, InvalidOperation

STOPPED = "budget stopped it"
UNSET = "budget is unset"


def block_reason(connection, run_id, estimate, environ=None, gateway_remaining=None):
    """Return the order note when the model call must not start, else None."""
    source = os.environ if environ is None else environ
    raw = source.get("RUN_BUDGET")
    if raw is None or str(raw).strip() == "":
        return UNSET
    try:
        budget = Decimal(str(raw).strip())
    except InvalidOperation:
        return UNSET
    if estimate is None:
        return STOPPED
    try:
        next_cost = Decimal(str(estimate))
    except InvalidOperation:
        return STOPPED
    spent = _spent(connection, run_id)
    if spent >= budget or spent + next_cost > budget:
        return STOPPED
    if _gateway_present(connection, run_id) and gateway_remaining is not None:
        try:
            remaining = Decimal(str(gateway_remaining))
        except InvalidOperation:
            return STOPPED
        if remaining <= 0:
            return STOPPED
    return None


def _spent(connection, run_id):
    if not run_id:
        return Decimal("0")
    rows = connection.execute(
        "SELECT stage_runs.cost AS cost FROM stage_runs "
        "JOIN orders ON orders.product_id = stage_runs.product_id "
        "WHERE orders.run_id = ?",
        (run_id,),
    ).fetchall()
    total = Decimal("0")
    for row in rows:
        total += _decimal(row["cost"])
    return total


def _gateway_present(connection, run_id):
    if not run_id:
        return False
    row = connection.execute(
        "SELECT model_gateway_address FROM runs WHERE run_id = ?",
        (run_id,),
    ).fetchone()
    if row is None:
        return False
    address = row["model_gateway_address"]
    return isinstance(address, str) and address.strip() != ""


def _decimal(value):
    if value is None or value == "":
        return Decimal("0")
    return Decimal(value)
