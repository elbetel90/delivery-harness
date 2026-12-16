"""Holiday mold fields. Version 1 stays readable and its rules stay in the copy.
"""

import json

from harness.discovery.change import write_change_mold

CHANGES = (
    ("H1", "Deliveries from 15 November through 31 December are in the holiday range."),
    ("H2", "The holiday refund window is 45 days."),
    ("H3", "Late credit is 10% after the label fee."),
    ("H4", "The approval limit is 150."),
    ("H5", "All other rules are unchanged."),
)


def encode_holiday(connection, product, previous_version, new_version, change_text):
    """Write the next mold with the four holiday changes and a link to the previous one."""
    extra = [
        {
            "question_id": question_id,
            "statement": statement,
            "reason": "The change order stated this. Other rules stay.",
            "is_default": False,
        }
        for question_id, statement in CHANGES
    ]
    return write_change_mold(
        connection,
        product,
        previous_version,
        new_version,
        change_text,
        extra_decisions=extra,
        policy_version="holiday",
    )


def policy_version(connection, product_id):
    """The version named on the product's current mold. Missing means version 1."""
    row = connection.execute(
        "SELECT current_mold_version FROM products WHERE product_id = ?",
        (product_id,),
    ).fetchone()
    if row is None or not row["current_mold_version"]:
        return "1"
    mold = connection.execute(
        "SELECT rules FROM mold_versions WHERE product_id = ? AND version = ?",
        (product_id, row["current_mold_version"]),
    ).fetchone()
    if mold is None or not mold["rules"]:
        return "1"
    try:
        parsed = json.loads(mold["rules"])
    except ValueError:
        return "1"
    if isinstance(parsed, dict) and parsed.get("policy_version") == "holiday":
        return "holiday"
    return "1"
