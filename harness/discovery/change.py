"""A change order gets its own question cap and a new mold version.

The previous mold stays readable. Rules the change did not mention are kept.
"""

import json

from harness.mold import read, store
from harness.questions import count

B36 = {
    "question_id": "B36",
    "statement": (
        "The 60-question cap is per order_id. A change order gets its own cap. "
        "Everything else stays the same."
    ),
    "reason": (
        "The cap is per order. A change is an order. "
        "Do not delete the old mold because the change says everything else stays the same."
    ),
    "is_default": True,
}


def question_count(order_id, connection):
    """How many questions this order_id has sent. A different order_id starts at 0."""
    return count(order_id, connection)


def write_change_mold(
    connection,
    product,
    previous_version,
    new_version,
    change_text,
    extra_decisions=None,
    policy_version=None,
    changed_at=None,
):
    """Write the next mold version linked to the previous one."""
    previous = read(product, previous_version, connection)
    decisions = []
    for item in previous["decisions"]:
        decisions.append(
            {
                "statement": item["statement"],
                "reason": item["reason"],
                "is_default": item["is_default"],
                "question_id": item["question_id"],
            }
        )
    for item in extra_decisions or ():
        decisions.append(
            {
                "statement": item["statement"],
                "reason": item["reason"],
                "is_default": item.get("is_default", True),
                "question_id": item["question_id"],
            }
        )
    decisions.append(
        {
            "statement": B36["statement"],
            "reason": B36["reason"],
            "is_default": True,
            "question_id": "B36",
        }
    )
    answers = []
    for item in previous["answers"]:
        answers.append(
            {
                "persona": item["persona"],
                "question": item["question"],
                "answer": item["answer"],
            }
        )
    answers.append(
        {
            "persona": "change",
            "question": "change request",
            "answer": change_text,
        }
    )
    rules_body = {
        "previous_version": previous_version,
        "text": previous["rules"],
        "kept": [item["statement"] for item in previous["decisions"]],
        "change": change_text,
    }
    if policy_version:
        rules_body["policy_version"] = policy_version
    if changed_at:
        rules_body["changed_at"] = changed_at
    if extra_decisions:
        rules_body["changes"] = [item["statement"] for item in extra_decisions]
    rules = json.dumps(rules_body)
    return store(
        product,
        new_version,
        rules,
        previous["services"],
        previous["success_measures"],
        decisions,
        answers,
        connection,
    )
