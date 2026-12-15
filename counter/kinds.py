"""Exact delivery-kind strings. A prefix is not a kind.

The table is data. A later order can pass a different map. Nothing here
trims the string or treats a bare schedule prefix as a report.
"""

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
    handler = app.kinds.get(body.get("kind"))
    if handler is None:
        return {"status": "rejected", "summary": "unknown kind"}
    return handler(app, body)
