"""Questions for personas that are not the four named discovery people.

Rule ids from that client are not inserted here.
"""


def questions_for(people):
    """Ask each persona what they decide, what the rules are, and which actions exist."""
    questions = []
    for person in people:
        persona_id = person["id"]
        questions.append(
            {"persona_id": persona_id, "question": "What do you decide?"}
        )
        questions.append(
            {"persona_id": persona_id, "question": "What are the rules?"}
        )
        questions.append(
            {"persona_id": persona_id, "question": "Which actions exist?"}
        )
    return questions


def select_planner(people):
    """Use the four-person plan, or this generic plan when that plan declines."""
    from harness.discovery.question_plan import matched_questions

    plan = matched_questions(people)
    if plan is None:
        return questions_for(people)
    return plan
