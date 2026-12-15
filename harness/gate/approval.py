"""A person stands behind the checks, or the operator sets the harness flag.

Intent checks are recorded as unproved. A green suite does not prove them.
"""

import json

INTENT_CHECK_IDS = ("intent",)
AWAITING = "checks are awaiting a person"


def approve_checks(connection, product_id, version, person, check_ids):
    """Record the person and the check ids they read."""
    if not isinstance(person, str) or person.strip() == "":
        raise ValueError("missing person")
    payload = _payload(check_ids)
    cursor = connection.execute(
        "UPDATE releases SET checks_approved_by = ?, checks_read = ? "
        "WHERE product_id = ? AND version = ?",
        (person.strip(), payload, product_id, version),
    )
    if cursor.rowcount != 1:
        raise ValueError("release not found")
    return {"checks_approved_by": person.strip(), "checks_read": payload}


def approved(connection, product_id, version, environ):
    """True when the harness flag is set or a person is recorded on the release."""
    if environ.get("CHECKS_APPROVED") == "1":
        return True
    row = connection.execute(
        "SELECT checks_approved_by FROM releases WHERE product_id = ? AND version = ?",
        (product_id, version),
    ).fetchone()
    if row is None:
        return False
    person = row["checks_approved_by"]
    return isinstance(person, str) and person.strip() != ""


def remember_reads(connection, product_id, version, check_ids):
    """Store check ids when the flag stands in and nobody has written them yet."""
    row = connection.execute(
        "SELECT checks_read FROM releases WHERE product_id = ? AND version = ?",
        (product_id, version),
    ).fetchone()
    if row is None or row["checks_read"]:
        return
    connection.execute(
        "UPDATE releases SET checks_read = ? WHERE product_id = ? AND version = ?",
        (_payload(check_ids), product_id, version),
    )


def _payload(check_ids):
    return json.dumps(
        {
            "read": [_check_id(item) for item in check_ids],
            "unproved": list(INTENT_CHECK_IDS),
        },
        sort_keys=True,
    )


def _check_id(item):
    if not isinstance(item, str) or item.strip() == "":
        raise ValueError("check id must be a string")
    return item
