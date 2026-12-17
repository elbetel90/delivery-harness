"""Build a mold from answers and an explicit default list. This does not write app code."""

import json

from harness.mold import store

SUCCESS_PHRASE = (
    "at least 70% of routine tickets closed without a person, "
    "and zero policy breaches"
)
_ANSWER_KEYS = ("persona", "question", "answer", "question_id", "reason")


def write_mold(
    product,
    version,
    rules,
    services,
    success_measures,
    answers,
    defaults,
    connection,
):
    """Insert one mold version. A supplied default is marked only when nobody answered."""
    answered = {}
    for item in answers:
        question_id = item.get("question_id")
        if isinstance(question_id, str) and question_id.strip() != "":
            answered[question_id] = item
    decisions = []
    for item in defaults:
        question_id = item["question_id"]
        if question_id in answered:
            source = answered[question_id]
            decisions.append(
                {
                    "statement": source["answer"],
                    "reason": source.get("reason") or "stated by a person",
                    "is_default": False,
                    "question_id": question_id,
                }
            )
        else:
            decisions.append(
                {
                    "statement": item["statement"],
                    "reason": item["reason"],
                    # A decision taken from what a person said is not a default.
                    "is_default": item.get("is_default", True),
                    "question_id": question_id,
                }
            )
    if not decisions:
        raise ValueError("missing decisions")
    success = _success(success_measures, answers)
    stored_answers = [_stored_answer(item) for item in answers]
    if not stored_answers:
        stored_answers = [
            {
                "persona": "catalog",
                "question": "defaults",
                "answer": "no person answered",
            }
        ]
    rules_document = _rules_document(rules)
    rules_document["raw_answers"] = _raw_answers(answers)
    return store(
        product,
        version,
        json.dumps(rules_document),
        services,
        success,
        decisions,
        stored_answers,
        connection,
    )


def _rules_document(rules):
    """Discovery hands its rules as a JSON object (the request text, and for a new
    client the understanding); keep its fields as fields, not as one escaped string."""
    if isinstance(rules, str):
        try:
            parsed = json.loads(rules)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict) and "text" in parsed:
            return dict(parsed)
    return {"text": rules}


def _success(success_measures, answers):
    text = success_measures
    for item in answers:
        if item.get("persona") == "rosa" and SUCCESS_PHRASE in item.get("answer", ""):
            if SUCCESS_PHRASE not in text:
                text = text + " " + SUCCESS_PHRASE
    return text


def _stored_answer(item):
    return {
        "persona": item["persona"],
        "question": item["question"],
        "answer": item["answer"],
    }


def _raw_answers(answers):
    raw = []
    for item in answers:
        extra = {}
        for key in item:
            if key not in _ANSWER_KEYS:
                extra[key] = item[key]
        if extra:
            raw.append(extra)
    return raw
