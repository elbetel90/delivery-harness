"""Payments calls. Amounts leave as integer cents. The key has no clock in it.

A refusal above remaining is stored on that same key and is not sent again.
"""

from counter.cents import to_cents

ACTIONS = ("refund", "credit", "exchange", "replacement", "label")


def refund(store, world, ticket_id, line_id, amount):
    return _money(store, world, "payments_refund", ticket_id, line_id, "refund", amount, True)


def credit(store, world, ticket_id, line_id, amount):
    return _money(store, world, "payments_credit", ticket_id, line_id, "credit", amount, True)


def exchange(store, world, ticket_id, line_id, amount):
    return _money(store, world, "payments_exchange", ticket_id, line_id, "exchange", amount, True)


def replacement(store, world, ticket_id, line_id):
    return _money(store, world, "payments_replacement", ticket_id, line_id, "replacement", None, False)


def label(store, world, ticket_id, line_id):
    """Record a free label. This is not a second charge on top of a deducted fee."""
    return _money(store, world, "payments_label", ticket_id, line_id, "label", None, False)


def key_for(ticket_id, line_id, action):
    if action not in ACTIONS:
        raise ValueError("unknown payment action")
    return "%s:%s:%s" % (ticket_id, line_id, action)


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
    return "above remaining" in text.lower()


def _money(store, world, tool, ticket_id, line_id, action, amount, with_amount):
    key = key_for(ticket_id, line_id, action)
    prior = store.effect(key)
    if prior is not None:
        return prior
    payload = {"line": line_id, "idempotency_key": key}
    cents = None
    if with_amount:
        cents = to_cents(amount)
        payload["amount"] = cents
    result = world.call(tool, payload)
    if with_amount and above_remaining(result):
        return store.add_effect(key, cents, action, result)
    if isinstance(result, dict) and result.get("refused"):
        return store.add_effect(key, cents, action, result)
    return store.add_effect(key, cents if cents is not None else 0, action, result)
