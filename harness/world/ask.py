"""ask_person guardrails. Over-long questions are refused, not truncated.

Question text is stored as the grading record. It is not a system prompt.
"""

import json

from harness.questions import count, record

LIMIT = 500
CAP = 60
FILL_DEFAULTS = "question cap reached; fill defaults"


class AskRefused(ValueError):
    """The question was not sent."""


def ask(client, connection, order_id, persona_id, question):
    """Send one question, or refuse before any network call."""
    if not isinstance(question, str):
        raise AskRefused("question must be a string")
    if len(question) > LIMIT:
        raise AskRefused("question exceeds 500 characters")
    if count(order_id, connection) >= CAP:
        raise AskRefused(FILL_DEFAULTS)
    result = client.call(
        "ask_person",
        {"persona_id": persona_id, "question": question},
        "factory",
    )
    answer = _answer(result)
    return record(order_id, persona_id, question, answer, connection)


def _answer(result):
    """The person's reply. The real shape is not yet seen, so common keys are read
    and anything else is kept as JSON rather than lost."""
    if isinstance(result, str):
        return result
    if isinstance(result, dict):
        # The world's envelope, {"ok", "data": {"answer": ...}, "error", "grade"}, is read through data.
        for key in ("answer", "reply", "text", "message", "content", "response", "data"):
            value = result.get(key)
            if isinstance(value, str) and value.strip():
                return value
            if isinstance(value, dict):
                nested = _answer_or_none(value)
                if nested:
                    return nested
    if result is None:
        raise AskRefused("ask_person returned nothing")
    return json.dumps(result, sort_keys=True)


def _answer_or_none(value):
    try:
        return _answer(value)
    except AskRefused:
        return None
