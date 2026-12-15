"""In-process ledger for one app process.

Money rows are unique on ticket, line, and action. A ticket keeps the policy
version stored the first time it is seen.
"""

from returns.money import money


class Store(object):
    def __init__(self):
        self.effects = {}
        self.approvals = {}
        self.by_approval = {}
        self.pending = {}
        self.tickets = {}

    def effect(self, key):
        return self.effects.get(key)

    def add_effect(self, key, amount_cents, action, detail):
        if key in self.effects:
            return self.effects[key]
        row = {
            "idempotency_key": key,
            "amount_cents": amount_cents,
            "action": action,
            "detail": detail,
        }
        self.effects[key] = row
        return row

    def approval_by_key(self, key):
        return self.approvals.get(key)

    def approval_by_id(self, approval_id):
        return self.by_approval.get(approval_id)

    def add_approval(self, key, approval_id, ticket_id, line_id, amount, summary, policy_version):
        if key in self.approvals:
            return self.approvals[key]
        row = {
            "idempotency_key": key,
            "approval_id": approval_id,
            "ticket_id": ticket_id,
            "line_id": line_id,
            "amount": format(money(amount), "f"),
            "summary": summary,
            "policy_version": policy_version,
            "event_id": None,
            "done": False,
        }
        self.approvals[key] = row
        if approval_id:
            self.by_approval[approval_id] = row
        return row

    def set_pending(self, ticket_id, line_id, amount):
        key = "%s:%s" % (ticket_id, line_id)
        self.pending[key] = format(money(amount), "f")
        return self.pending[key]

    def pending_amount(self, ticket_id, line_id):
        return self.pending.get("%s:%s" % (ticket_id, line_id))

    def remember_ticket(self, ticket_id, policy_version):
        row = self.tickets.get(ticket_id)
        if row is None:
            row = {"policy_version": policy_version}
            self.tickets[ticket_id] = row
        return row
