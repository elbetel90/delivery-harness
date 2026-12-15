"""Order the rules and price one return. Amounts come from the order, not the message."""

import datetime
from decimal import Decimal

from returns.decision import Decision
from returns.money import as_date, days_since, money, within_anniversary
from returns.versions import bind

_SHARE = Decimal("0.85")


def decide(facts, policy_version="1", policy=None):
    """Decide one ticket under the policy version bound when it was opened."""
    document = bind(policy_version, policy)
    version = document["version"]
    if _flag(facts, "injury", "injury_or_safety") or _flag(facts, "legal_threat"):
        return _stop("hand_to_person", ["R11"], version)
    if not _identified(facts):
        return _stop("ask_identifier", ["R9"], version)
    if _flag(facts, "open_dispute") or int(facts.get("returns_in_90_days") or 0) > 3:
        return _stop("hand_to_person", ["R11"], version)
    if _flag(facts, "final_sale") and not _error(facts):
        return _stop("decline", ["R4"], version)
    if _error(facts) and _covered(facts):
        return _error_result(facts, document)
    if not _unused(facts) or _day(facts) > int(document["credit_days"]):
        return _stop("no_return", ["R2"], version)
    return _priced(facts, document)


def refund_window_days(delivery_date, virtual_now, policy_version="1"):
    """45 days only for a holiday-season delivery. Every other delivery stays at 30."""
    document = bind(policy_version)
    if document["version"] != "holiday":
        return int(document["refund_days"])
    delivery = as_date(delivery_date)
    start, end = _season(as_date(virtual_now))
    if start <= delivery <= end:
        return int(document["holiday_refund_days"])
    return int(document["refund_days"])


def _priced(facts, document):
    version = document["version"]
    day = _day(facts)
    window = _window(facts, document)
    base, clauses = _merchandise(facts)
    if day <= window:
        kind = "refund"
        clauses = ["R1"] + clauses
    else:
        kind = "credit_offer"
        clauses = ["R2"] + clauses
    if _flag(facts, "missing_parts", "incomplete"):
        base = money(base * _SHARE)
        clauses.append("R7")
    amount = base - money(document["label_fee"])
    clauses.append("R5")
    if _flag(facts, "gift_recipient", "gift_recipient_speaking") and kind == "refund":
        kind = "credit"
        clauses = ["R8"] + [item for item in clauses if item != "R8"]
    exchange_amount = None
    if kind == "credit_offer" and document["version"] == "holiday":
        exchange_amount = amount
        amount = money(amount * Decimal(document["late_credit_rate"]))
    amount, clauses = _cap(amount, facts, clauses)
    needs, clauses = _approval(amount, document, clauses)
    return Decision(
        kind,
        clauses,
        amount=amount,
        exchange=kind == "credit_offer",
        needs_approval=needs,
        policy_version=version,
        exchange_amount=exchange_amount,
    )


def _error_result(facts, document):
    version = document["version"]
    base, clauses = _merchandise(facts)
    fallback = base + money(facts.get("shipping") or "0")
    clauses = ["R3", "R5"] + [item for item in clauses if item not in ("R3", "R5")]
    gift = _flag(facts, "gift_recipient", "gift_recipient_speaking")
    if _flag(facts, "replacement_declined", "replacement_out_of_stock"):
        kind = "credit" if gift else "refund"
        if gift:
            clauses = ["R8"] + clauses
        amount, clauses = _cap(fallback, facts, clauses)
        needs, clauses = _approval(amount, document, clauses)
        return Decision(
            kind,
            clauses,
            amount=amount,
            needs_approval=needs,
            policy_version=version,
        )
    if gift:
        clauses = ["R8"] + clauses
    return Decision(
        "replacement",
        clauses,
        policy_version=version,
        fallback_amount=fallback,
        free_label=True,
        needs_approval=False,
    )


def _merchandise(facts):
    kit = facts.get("kit")
    if kit:
        share = _kit_total(kit)
        return share, ["R12"]
    lines = facts.get("lines")
    if lines:
        total = money("0")
        for line in lines:
            total = total + money(line.get("price_paid") or line.get("price") or "0")
        return total, []
    return money(facts.get("price_paid") or facts.get("price") or "0"), []


def _kit_total(kit):
    parts = kit.get("parts")
    if parts:
        listed = Decimal("0")
        for part in parts:
            listed = listed + Decimal(part["list_price"])
        total = money("0")
        price = Decimal(kit["kit_price"])
        for part in parts:
            if part.get("returned", True) is False:
                continue
            total = total + money(price * Decimal(part["list_price"]) / listed)
        return total
    return money(
        Decimal(kit["kit_price"]) * Decimal(kit["part_list"]) / Decimal(kit["sum_list"])
    )


def _cap(amount, facts, clauses):
    if facts.get("remaining") is None:
        return amount, clauses
    ceiling = money(facts["remaining"])
    if amount > ceiling:
        return ceiling, clauses + ["R6"]
    return amount, clauses


def _approval(amount, document, clauses):
    if amount > money(document["approval_limit"]):
        return True, clauses + ["R10"]
    return False, clauses


def _window(facts, document):
    if document["version"] != "holiday":
        return int(document["refund_days"])
    return refund_window_days(facts["delivered_on"], facts["virtual_now"], "holiday")


def _season(virtual_now):
    if (virtual_now.month, virtual_now.day) >= (11, 15):
        year = virtual_now.year
    else:
        year = virtual_now.year - 1
    return datetime.date(year, 11, 15), datetime.date(year, 12, 31)


def _day(facts):
    if facts.get("delivered_on") and facts.get("virtual_now"):
        return days_since(facts["delivered_on"], facts["virtual_now"])
    return int(facts["day"])


def _covered(facts):
    if facts.get("delivered_on") and facts.get("virtual_now"):
        return within_anniversary(facts["delivered_on"], facts["virtual_now"])
    return int(facts.get("day") or 0) <= 365


def _unused(facts):
    worn = facts.get("worn_or_unused")
    if worn == "worn":
        return False
    if worn == "unused":
        return True
    return bool(facts.get("unused", True)) and bool(facts.get("original_condition", True))


def _error(facts):
    return _flag(facts, "defective", "damaged_on_arrival", "wrong_item")


def _identified(facts):
    if "identified" in facts:
        return bool(facts["identified"])
    return bool(facts.get("order_id") or facts.get("order_number"))


def _flag(facts, *names):
    for name in names:
        if facts.get(name):
            return True
    return False


def _stop(kind, clauses, version):
    return Decision(kind, clauses, policy_version=version)
