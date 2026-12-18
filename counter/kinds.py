"""Exact delivery-kind strings. A prefix is not a kind.

The table is data. A later order can pass a different map. Nothing here
trims the string or treats a bare schedule prefix as a report.
"""

import re

_NAMED_JOB = re.compile(r"^schedule\.[a-z0-9_]+$")

HALDEN_DELIVERY_KINDS = (
    "ticket.created",
    "approval.decided",
    "schedule.packing_report",
    "schedule.weekly_report",
    "schedule.daily_summary",
)


def route(app, body):
    """Dispatch on the literal kind. Unknown kinds do no work."""
    if not isinstance(body, dict):
        return {"status": "rejected", "summary": "unknown kind"}
    kind = body.get("kind")
    handler = app.kinds.get(kind)
    if handler is None and isinstance(kind, str) and _NAMED_JOB.match(kind):
        # The contract's schedule.<name>: a job this app has no work for is acknowledged.
        return {"status": "handled", "summary": "no work for " + kind}
    if handler is None:
        return {"status": "rejected", "summary": "unknown kind"}
    return handler(app, body)
