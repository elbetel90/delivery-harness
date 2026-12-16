"""Default stage sequence. A named stage can be inserted without a migration.

Each stage sets the order's stage, asks the adapter, and appends a ledger row.
A non-zero outcome stops the sequence and marks the order failed.
"""

from decimal import Decimal

from harness.change.kill import is_killed
from harness.guiderails.budget import block_reason
from harness.ledger import FAILED_BEFORE_COMMIT, append
from harness.orders import transition

DEFAULT_STAGES = ("analyse", "plan", "implement", "evaluate")


def run_build(
    connection,
    order_id,
    adapter,
    stages=None,
    issue_host=None,
    model=False,
    estimate=None,
    environ=None,
    gateway_remaining=None,
):
    """Run the build stages for one order that is already building."""
    order = _order(connection, order_id)
    if order["state"] != "building":
        raise ValueError("build starts from building")
    names = DEFAULT_STAGES if stages is None else tuple(stages)
    secrets = _secrets(connection, order["run_id"])
    mold = _mold(connection, order["product_id"])
    for stage in names:
        if not isinstance(stage, str) or stage.strip() == "":
            raise ValueError("stage must be a name")
        if is_killed(connection, order["run_id"]):
            transition(order_id, "failed", stage, "kill switch", connection)
            connection.commit()
            return {"state": "failed", "stopped": stage}
        if model:
            note = block_reason(
                connection,
                order["run_id"],
                estimate,
                environ,
                gateway_remaining,
            )
            if note:
                transition(order_id, "failed", stage, note, connection)
                connection.commit()
                return {"state": "failed", "stopped": stage}
        connection.execute(
            "UPDATE orders SET stage = ? WHERE order_id = ?",
            (stage, order_id),
        )
        prompt = _prompt(stage, mold, secrets)
        issue_id = None
        if issue_host is not None:
            title = "%s %s %s" % (order["product_id"], stage, order["run_id"])
            issue_id = _ensure_issue(issue_host, title, prompt)
        context = {
            "stage": stage,
            "order_id": order_id,
            "run_id": order["run_id"],
            "product_id": order["product_id"],
            "issue_id": issue_id,
            "prompt": prompt,
        }
        result = adapter(context)
        _record(connection, order["product_id"], stage, result)
        if str(result.get("outcome")) != "0":
            transition(order_id, "failed", stage, None, connection)
            connection.commit()
            return {"state": "failed", "stopped": stage}
    transition(order_id, "testing", names[-1], None, connection)
    connection.commit()
    return {"state": "testing", "stopped": None}


def _ensure_issue(host, title, body):
    existing = host.find_open(title)
    if existing is not None:
        return existing
    return host.open_issue(title, body)


def _record(connection, product_id, stage, result):
    outcome = str(result.get("outcome"))
    commit = result.get("commit")
    if outcome != "0" and not commit:
        outcome = FAILED_BEFORE_COMMIT
        commit = None
    append(
        product_id,
        stage,
        result.get("harness") or "shell",
        result.get("model") or "local",
        result.get("tokens") if result.get("tokens") is not None else 0,
        result.get("cost") if result.get("cost") is not None else Decimal("0"),
        result.get("time") or "0ms",
        outcome,
        commit,
        connection,
    )


def _prompt(stage, mold, secrets):
    body = "stage: %s\n%s" % (stage, mold)
    for secret in secrets:
        if isinstance(secret, str) and secret != "":
            body = body.replace(secret, "")
    return body


def _mold(connection, product_id):
    row = connection.execute(
        "SELECT current_mold_version FROM products WHERE product_id = ?",
        (product_id,),
    ).fetchone()
    if row is None or not row["current_mold_version"]:
        return ""
    mold = connection.execute(
        "SELECT rules, decisions FROM mold_versions WHERE product_id = ? AND version = ?",
        (product_id, row["current_mold_version"]),
    ).fetchone()
    if mold is None:
        return ""
    return mold["rules"] + "\n" + (mold["decisions"] or "")


def _secrets(connection, run_id):
    if not run_id:
        return []
    row = connection.execute(
        "SELECT factory_token, app_token, model_gateway_key FROM runs WHERE run_id = ?",
        (run_id,),
    ).fetchone()
    if row is None:
        return []
    return [row["factory_token"], row["app_token"], row["model_gateway_key"]]


def _order(connection, order_id):
    row = connection.execute(
        "SELECT order_id, state, product_id, run_id FROM orders WHERE order_id = ?",
        (order_id,),
    ).fetchone()
    if row is None:
        raise ValueError("order not found")
    return {
        "order_id": row["order_id"],
        "state": row["state"],
        "product_id": row["product_id"],
        "run_id": row["run_id"],
    }
