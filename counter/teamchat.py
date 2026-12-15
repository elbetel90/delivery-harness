"""Ask for an approval. The same key does not create a second approval id."""

from counter.cents import to_cents

CHANNEL = "refund-approvals"


def request_approval(store, world, ticket_id, line_id, amount, summary, policy_version):
    key = "%s:%s:approval" % (ticket_id, line_id)
    prior = store.approval_by_key(key)
    if prior is not None:
        return prior
    result = world.call(
        "teamchat_request_approval",
        {
            "amount": to_cents(amount),
            "summary": summary,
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
    )
