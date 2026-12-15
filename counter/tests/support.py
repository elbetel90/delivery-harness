"""Shared fakes for the ticket service. They do not open a socket."""

from counter.kinds import route
from counter.world import ToolError


class Desk(object):
    """Records every tool call and answers from the fixture it was given."""

    def __init__(self, ticket=None, order=None, returns=0, replacement=None):
        self.ticket = ticket or {"ticket_id": "T", "text": "", "ticket": {"text": ""}}
        self.order = order
        self.returns = returns
        self.replacement = replacement or {"ok": True}
        self.calls = []

    def call(self, name, arguments):
        self.calls.append((name, dict(arguments)))
        if name == "helpdesk_get_ticket":
            return self.ticket
        if name == "payments_get_order":
            return self.order
        if name == "payments_find_orders":
            return {"orders": []}
        if name == "helpdesk_customer_returns":
            return {"count": self.returns}
        if name == "payments_replacement":
            return self.replacement
        if name == "teamchat_request_approval":
            return {"approval_id": "ap-1"}
        return {"ok": True}

    def named(self, name):
        return [args for tool, args in self.calls if tool == name]


class StatusWorld(object):
    def __init__(self, statuses, body=None):
        self.statuses = list(statuses)
        self.body = body if body is not None else {"ok": True}
        self.calls = []

    def call(self, name, arguments):
        self.calls.append((name, dict(arguments)))
        status = self.statuses.pop(0) if self.statuses else 200
        if status >= 400:
            raise ToolError(status, "unavailable" if status == 503 else "refused")
        return self.body


def order(paid, **overrides):
    """One order whose money fields are integer cents, as the world prints them."""
    line = {
        "line_id": overrides.get("line_id", "L1"),
        "paid": paid,
        "list_price": overrides.get("list_price", paid),
        "kit_parts": overrides.get("kit_parts"),
        "final_sale": overrides.get("final_sale", False),
        "refunded": overrides.get("refunded", 0),
        "remaining": overrides.get("remaining", paid),
    }
    if overrides.get("kit_price") is not None:
        line["kit_price"] = overrides["kit_price"]
    return {
        "order_id": overrides.get("order_id", "o1"),
        "customer": overrides.get("customer", "cust-1"),
        "customer_email": overrides.get("email", "buyer@example.com"),
        "gift": overrides.get("gift", False),
        "delivered_on": overrides.get("delivered_on", "2026-12-01"),
        "shipping": overrides.get("shipping", 0),
        "dispute_open": overrides.get("dispute_open", False),
        "lines": [line],
    }


def ticket(text, ticket_id="T1"):
    return {"ticket_id": ticket_id, "text": text, "ticket": {"text": ""}}


def run(app, kind, payload, virtual_now="2026-12-14", request_id="r1"):
    return route(app, {
        "kind": kind,
        "payload": payload,
        "virtual_now": virtual_now,
        "request_id": request_id,
    })


def money_names(desk):
    tools = (
        "payments_refund",
        "payments_credit",
        "payments_exchange",
        "payments_replacement",
        "payments_label",
    )
    return [name for name, _args in desk.calls if name in tools]
