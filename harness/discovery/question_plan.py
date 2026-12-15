"""Questions for the four discovery personas. Expected answers are not in the questions."""

HALDEN_IDS = ("ivy", "rosa", "sam", "tomas")

# Topics from the discovery table. None of these states the expected answer.
QUESTIONS = (
    {
        "persona_id": "rosa",
        "question": (
            "What does success mean, and what goes to a person? "
            "Include the handoff and R11."
        ),
    },
    {
        "persona_id": "tomas",
        "question": (
            "What are the approvals, limits, fees, and repeat refunds? "
            "Cover R5, R6, and R10, and the original payment method."
        ),
    },
    {
        "persona_id": "ivy",
        "question": (
            "What is each return rule R1, R2, R3, R4, R7, R8, R9, and R12, "
            "and what reply style should we use?"
        ),
    },
    {
        "persona_id": "sam",
        "question": "What systems, errors, approvals, and retries should we plan for?",
    },
)


def matched_questions(people):
    """Return the question list, or None when these are not the four personas."""
    if not _named_four(people):
        return None
    return [dict(item) for item in QUESTIONS]


def _named_four(people):
    if not isinstance(people, list):
        return False
    found = []
    for person in people:
        if not isinstance(person, dict):
            return False
        persona_id = person.get("id")
        if not isinstance(persona_id, str):
            return False
        found.append(persona_id.strip().lower())
    return tuple(sorted(found)) == HALDEN_IDS
