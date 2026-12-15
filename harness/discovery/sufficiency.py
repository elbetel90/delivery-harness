"""Slots that mean the mold is enough to build. Asking still happens first."""

# One catalog question id fills each slot.
SLOTS = (
    ("windows", "B18"),
    ("label_fee", "B8"),
    ("cap", "B45"),
    ("approval_limit", "B21"),
    ("approval_channel", "B49"),
    ("handoff", "B12"),
    ("gift", "B27"),
    ("identification", "B25"),
    ("kit", "B46"),
    ("reply_signature", "B48"),
    ("idempotency", "B15"),
    ("retry_503", "B14"),
    ("virtual_time_day_count", "B17"),
    ("success_metric", "B13"),
)


def sufficient(mold):
    """True when every slot has a decision, from an answer or a default."""
    return missing_slots(mold) == []


def slot_decisions(mold):
    """Return the decision that fills each slot."""
    by_id = {}
    for decision in mold["decisions"]:
        by_id[decision["question_id"]] = decision
    found = []
    for name, question_id in SLOTS:
        decision = by_id.get(question_id)
        if decision is not None:
            found.append((name, decision))
    return found


def missing_slots(mold):
    by_id = {}
    for decision in mold["decisions"]:
        by_id[decision["question_id"]] = decision
    missing = []
    for name, question_id in SLOTS:
        if question_id not in by_id:
            missing.append(name)
    return missing
