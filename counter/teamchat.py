"""Ask for an approval. The same key does not create a second approval id."""

from counter.cents import to_cents
from counter.world import unwrap

CHANNEL = "refund-approvals"


def request_approval(store, world, ticket_id, line_id, amount, summary, policy_version, context=None):
    """Ask in refund-approvals. The subject is the ticket; the reason names the clauses."""
    context = context or {}
    key = "%s:%s:approval" % (ticket_id, line_id)
    prior = store.approval_by_key(key)
    if prior is not None:
        return prior
    result = world.call(
        "teamchat_request_approval",
        {
            "amount": to_cents(amount),
            "reason": context.get("reason") or "refund above the approval limit (R10)",
            "subject": "ticket %s" % ticket_id,
            "idempotency_key": key,
            "channel": CHANNEL,
        },
    )
    result = unwrap(result)
    approval_id = approval_id_of(result)
    return store.add_approval(
        key,
        approval_id,
        ticket_id,
        line_id,
        amount,
        summary,
        policy_version,
        context=context,
    )


def approval_id_of(value):
    """The approval id, however the world names it: approval_id, id, or under approval."""
    if isinstance(value, (str, int)) and not isinstance(value, bool) and str(value).strip():
        return str(value)
    if not isinstance(value, dict):
        return None
    for name in ("approval_id", "approvalId", "id", "request_id"):
        found = value.get(name)
        if isinstance(found, (str, int)) and not isinstance(found, bool) and str(found).strip():
            return str(found)
    nested = value.get("approval") or value.get("request")
    if isinstance(nested, dict):
        return approval_id_of(nested)
    return None
