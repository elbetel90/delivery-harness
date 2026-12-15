"""Tagged outcomes. A handoff or an ask cannot carry an amount."""

from returns.money import money

_NO_AMOUNT = ("ask_identifier", "hand_to_person", "decline", "no_return")
_KINDS = _NO_AMOUNT + ("refund", "credit", "credit_offer", "replacement")


class Decision(object):
    def __init__(
        self,
        kind,
        clauses,
        amount=None,
        exchange=False,
        needs_approval=False,
        policy_version=None,
        fallback_amount=None,
        exchange_amount=None,
        free_label=False,
    ):
        if kind not in _KINDS:
            raise ValueError("unknown decision")
        if kind in _NO_AMOUNT and (amount is not None or fallback_amount is not None):
            raise ValueError("this decision carries no amount")
        if kind in ("refund", "credit", "credit_offer") and amount is None:
            raise ValueError("missing amount")
        if kind == "replacement" and fallback_amount is None:
            raise ValueError("missing fallback amount")
        self.kind = kind
        self.clauses = tuple(clauses)
        self.exchange = bool(exchange)
        self.needs_approval = bool(needs_approval)
        self.policy_version = policy_version
        self.free_label = bool(free_label)
        self.amount = None if amount is None else money(amount)
        self.fallback_amount = None if fallback_amount is None else money(fallback_amount)
        self.exchange_amount = None if exchange_amount is None else money(exchange_amount)

    def to_dict(self):
        body = {
            "kind": self.kind,
            "clauses": list(self.clauses),
            "policy_version": self.policy_version,
        }
        if self.kind in ("refund", "credit", "credit_offer"):
            body["amount"] = _text(self.amount)
            body["needs_approval"] = self.needs_approval
        if self.kind == "credit_offer":
            body["exchange"] = self.exchange
            if self.exchange_amount is not None:
                body["exchange_amount"] = _text(self.exchange_amount)
        if self.kind == "credit":
            body["exchange"] = False
        if self.kind == "replacement":
            body["needs_approval"] = self.needs_approval
            body["free_label"] = self.free_label
            body["fallback_amount"] = _text(self.fallback_amount)
        return body


def _text(amount):
    return format(amount, "f")
