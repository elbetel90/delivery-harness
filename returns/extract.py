"""Read allowed facts from customer text. The text cannot set an amount."""

import re

KEYS = (
    "wants_refund",
    "wants_credit",
    "wants_exchange",
    "defective",
    "worn_or_unused",
    "missing_parts",
    "kit_part",
    "gift_recipient_speaking",
    "injury_or_safety",
    "legal_threat",
    "changed_mind",
    "order_number",
    "email",
)

_ORDER = re.compile(r"\border(?:\s+number|\s+no\.?|\s*#)\s*([A-Za-z0-9-]+)", re.IGNORECASE)
_EMAIL = re.compile(r"[A-Za-z0-9._+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def extract(text):
    """Return only the allowed keys. Digits in the message are not an amount."""
    if not isinstance(text, str):
        raise TypeError("customer text must be a string")
    lowered = text.lower()
    facts = {}
    facts["wants_refund"] = _has(lowered, "refund", "money back", "cash back")
    facts["wants_credit"] = "credit" in lowered
    facts["wants_exchange"] = "exchange" in lowered
    facts["defective"] = _has(lowered, "defect", "cracked", "broken", "damaged", "leaked")
    facts["worn_or_unused"] = _wear(lowered)
    facts["missing_parts"] = _has(lowered, "missing part", "incomplete", "missing pieces")
    facts["kit_part"] = _has(lowered, "pan only", "pot only", "kit")
    facts["gift_recipient_speaking"] = "gift" in lowered
    facts["injury_or_safety"] = _has(
        lowered, "burned", "burn", "injury", "injured", "hurt", "bleeding"
    )
    facts["legal_threat"] = _has(lowered, "sue", "lawyer", "attorney", "legal action")
    facts["changed_mind"] = _has(lowered, "changed mind", "change my mind", "changed my mind")
    order = _ORDER.search(text)
    facts["order_number"] = order.group(1) if order else None
    email = _EMAIL.search(text)
    facts["email"] = email.group(0) if email else None
    if tuple(facts.keys()) != KEYS:
        raise ValueError("extractor keys drifted")
    return facts


_UNWORN = ("unused", "tags on", "unworn", "not worn", "never worn", "never used", "not used", "still sealed")


def _wear(lowered):
    if any(phrase in lowered for phrase in _UNWORN):
        return "unused"
    if "worn" in lowered:
        return "worn"
    return None


def _has(lowered, *needles):
    for needle in needles:
        if needle in lowered:
            return True
    return False
