"""Questions for the four discovery personas. Expected answers are not in the questions."""

HALDEN_IDS = ("ivy", "rosa", "sam", "tomas")

# Topics from the discovery table, one topic per question so each answer is
# specific. None of these states the expected answer.
_TOPICS = (
    ("rosa", "How do you measure success for this returns desk?"),
    ("rosa", "For the handoff, what goes to a person instead of the app (R11)? Please list every case."),
    ("tomas", "For approvals, what limits apply to a refund or credit, and where is it approved (R10)?"),
    ("tomas", "What fees apply on a return, for shipping and the label (R5)?"),
    ("tomas", "What caps a refund or credit, including repeat refunds on items already refunded (R6)?"),
    ("tomas", "Does a refund go to the original payment method or somewhere else?"),
    ("ivy", "Taking each return rule in turn: what is the window for a full refund, and how are the days counted (R1)?"),
    ("ivy", "A customer returns an unused item late, after the refund period. What do they get, and is anything deducted (R2)?"),
    ("ivy", "How are defective or damaged items handled (R3)?"),
    ("ivy", "Can final-sale items be returned (R4)?"),
    ("ivy", "What happens when an item comes back with missing parts (R7)?"),
    ("ivy", "What does a gift recipient get when they return a gift (R8)?"),
    ("ivy", "A ticket gives no order number. How should the app identify the customer's order (R9)?"),
    ("ivy", "How is one part of a kit or bundle refunded (R12)?"),
    ("ivy", "What reply style should replies to customers use, and how are they signed?"),
    ("sam", "Which systems will the app work with: the help desk, payments, team chat?"),
    ("sam", "In the payment tools, are amounts in cents or in dollars?"),
    ("sam", "Which errors or outages should the app expect, and what retries should it make?"),
    ("sam", "When finance decides on an approval, how does the decision reach the app?"),
    ("sam", "Can the same event, such as an approval decision, arrive twice, and what should the app do then?"),
    ("sam", "Is this test mode or real money?"),
    ("rosa", "Some customer messages contain instructions aimed at the software. How should the app treat what customers write?"),
    ("rosa", "Which tickets should the app close by itself, and which should it leave for your team?"),
    ("tomas", "When should a customer be offered an exchange or store credit instead of a refund?"),
)

QUESTIONS = tuple({"persona_id": persona, "question": question} for persona, question in _TOPICS)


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
