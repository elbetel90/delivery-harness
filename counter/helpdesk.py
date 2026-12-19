"""Help-desk calls. A 503 is retried at most three times, inside the deadline.

A 4xx is not retried. Status values are only the three the guide names.
"""

import time

from counter.world import ToolError, unwrap

ALLOWED_STATUS = ("waiting_on_customer", "with_person", "solved")
MAX_ATTEMPTS = 4


class DeadlineError(Exception):
    """The remaining budget ran out. The caller must not keep waiting."""


def get_ticket(world, ticket_id, deadline=None, clock=None):
    return invoke(
        world,
        "helpdesk_get_ticket",
        {"ticket_id": ticket_id},
        deadline,
        clock,
    )


def customer_returns(world, customer, days=90, deadline=None, clock=None):
    return invoke(
        world,
        "helpdesk_customer_returns",
        {"customer": customer, "days": days},
        deadline,
        clock,
    )


def reply(world, ticket_id, line_id, text, deadline=None, clock=None):
    return invoke(
        world,
        "helpdesk_reply",
        {
            "ticket_id": ticket_id,
            "text": text,
            "idempotency_key": _key(ticket_id, line_id, "reply"),
        },
        deadline,
        clock,
    )


def note(world, ticket_id, line_id, text, deadline=None, clock=None):
    return invoke(
        world,
        "helpdesk_note",
        {
            "ticket_id": ticket_id,
            "text": text,
            "idempotency_key": _key(ticket_id, line_id, "note"),
        },
        deadline,
        clock,
    )


def set_status(world, ticket_id, line_id, status, deadline=None, clock=None):
    if status not in ALLOWED_STATUS:
        raise ValueError("status is not allowed")
    return invoke(
        world,
        "helpdesk_set_status",
        {
            "ticket_id": ticket_id,
            "status": status,
            "idempotency_key": _key(ticket_id, line_id, "status"),
        },
        deadline,
        clock,
    )


def invoke(world, name, arguments, deadline=None, clock=None):
    """Try once, then retry HTTP 503 up to three more times."""
    now = clock or time.monotonic
    attempt = 0
    while attempt < MAX_ATTEMPTS:
        if deadline is not None and now() >= deadline:
            raise DeadlineError("deadline missed")
        attempt += 1
        try:
            return unwrap(world.call(name, arguments))
        except ToolError as exc:
            if exc.status != 503 or attempt >= MAX_ATTEMPTS:
                raise
    raise DeadlineError("deadline missed")


def _key(ticket_id, line_id, action):
    line = line_id if line_id else "none"
    return "%s:%s:%s" % (ticket_id, line, action)
