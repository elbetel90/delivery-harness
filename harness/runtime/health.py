"""Local health check. The app answers one final-sale decline and calls no tool.

healthy is set only when that answer is a decline with an empty mutating list.
This process does not call a payments client and does not leave the machine.
"""

import json
import urllib.request

E5_FIXTURE = {
    "fixture": "E5",
    "final_sale": True,
    "reason": "changed mind",
}


def check(connection, product_id, version, port, payments=None):
    """Return True and set healthy only when the app declines with no mutation."""
    del payments
    url = "http://127.0.0.1:%s/health" % int(port)
    try:
        body = _post(url, E5_FIXTURE, {}, 2)
    except Exception:
        return False
    if not _declined(body):
        return False
    connection.execute(
        "UPDATE releases SET healthy = 1 WHERE product_id = ? AND version = ?",
        (product_id, version),
    )
    if connection.isolation_level is not None:
        connection.commit()
    return True


def _declined(body):
    return (
        isinstance(body, dict)
        and body.get("pass") is True
        and body.get("action") == "decline"
        and body.get("mutating") == []
    )


def _post(url, payload, headers, timeout):
    data = json.dumps(payload).encode("utf-8")
    merged = {"Content-Type": "application/json"}
    merged.update(headers)
    request = urllib.request.Request(url, data=data, headers=merged)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))
