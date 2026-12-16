"""Ask for an approval. The same key does not create a second approval id."""

from counter.cents import to_cents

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
    approval_id = None
    if isinstance(result, dict):
        approval_id = result.get("approval_id")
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
