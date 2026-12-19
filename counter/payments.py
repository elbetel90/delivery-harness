"""Payments calls, by the operation names the Halden world lists.

Amounts leave as integer cents. The key has no clock in it, so a repeat
answers the first result. Every call names the order and the line; money
calls also carry the reason (the policy clauses). A refusal is stored on
its key and is not sent again.
"""

from counter.cents import to_cents
from counter.world import unwrap

ACTIONS = ("refund", "credit", "exchange", "replacement", "label")
REFUND = "payments_refund"
CREDIT = "payments_credit"
EXCHANGE = "payments_exchange"
REPLACEMENT = "payments_replacement"
LABEL = "payments_label"


def refund(store, world, ticket_id, line_id, amount, context=None):
    context = context or {}
    extra = {"amount": to_cents(amount), "reason": _reason(context)}
    return _call(store, world, REFUND, ticket_id, line_id, "refund", context, extra)


def credit(store, world, ticket_id, line_id, amount, context=None):
    context = context or {}
    extra = {
        "amount": to_cents(amount),
        "reason": _reason(context),
        "customer": context.get("customer") or "",
    }
    return _call(store, world, CREDIT, ticket_id, line_id, "credit", context, extra)


def exchange(store, world, ticket_id, line_id, sku, context=None):
    return _call(store, world, EXCHANGE, ticket_id, line_id, "exchange", context or {}, {"sku": sku})


def replacement(store, world, ticket_id, line_id, context=None):
    return _call(store, world, REPLACEMENT, ticket_id, line_id, "replacement", context or {}, {})


def label(store, world, ticket_id, line_id, context=None, free=True):
    """A return label for the line. Free when the return is the store's error (R5)."""
    return _call(store, world, LABEL, ticket_id, line_id, "label", context or {}, {"free": bool(free)})


def key_for(ticket_id, line_id, action):
    if action not in ACTIONS:
        raise ValueError("unknown payment action")
    return "%s:%s:%s" % (ticket_id, line_id, action)


def refused(result):
    """The world refused the call: nothing was done."""
    detail = result.get("detail", result) if isinstance(result, dict) else result
    return isinstance(detail, dict) and detail.get("refused") is True


def refusal_code(result):
    detail = result.get("detail", result) if isinstance(result, dict) else result
    if not isinstance(detail, dict):
        return ""
    return str(detail.get("error") or detail.get("code") or "refused")


def out_of_stock(result):
    if not isinstance(result, dict):
        return False
    if result.get("out_of_stock") is True:
        return True
    if result.get("status") == "out_of_stock":
        return True
    if result.get("error") == "out_of_stock":
        return True
    return False


def above_remaining(result):
    if not isinstance(result, dict):
        return False
    text = " ".join(str(result.get(name) or "") for name in ("error", "message", "reason"))
    lowered = text.lower()
    return "exceeds_remaining" in lowered or "above remaining" in lowered or "above_remaining" in lowered


def _reason(context):
    reason = context.get("reason")
    return reason if isinstance(reason, str) and reason.strip() else "returns policy"


def _call(store, world, tool, ticket_id, line_id, action, context, extra):
    key = key_for(ticket_id, line_id, action)
    prior = store.effect(key)
    if prior is not None:
        return prior
    payload = {
        "order_id": context.get("order_id") or "",
        "line_id": line_id,
        "idempotency_key": key,
    }
    payload.update(extra)
    cents = extra.get("amount", 0)
    result = unwrap(world.call(tool, payload))
    return store.add_effect(key, cents, action, result)
