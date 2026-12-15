"""Fallback statements copied from project-breakdown.md section 7.

The statement text is the default column. It is not a paraphrase.
"""


def _item(question_id, statement, reason):
    return {
        "question_id": question_id,
        "statement": statement,
        "reason": reason,
    }


# B21 keeps the source sentence and the acceptance sentence.
CATALOG = (
    _item(
        "B8",
        "Match E1's observable: one refund of price minus 8, and do not create a second charge unless practice shows the label tool is required to record a label. Ask Sam. Mark the choice a default.",
        "Calling label plus refund could double-charge or fail idempotency.",
    ),
    _item(
        "B9",
        "Reply with the offer, set waiting_on_customer, and do not call credit or exchange until a later customer message chooses. The expected result says offer and waiting, not credit issued.",
        "A premature credit changes the world state that grading reads.",
    ),
    _item(
        "B11",
        "On approval.decided rejected: do not refund or credit. Reply citing R10. Status is unspecified. Ask Rosa or Ivy. Default status with_person is a marked default, not a source rule.",
        "A rejection that falls through into payments_refund is a policy breach.",
    ),
    _item(
        "B12",
        "Set with_person. Send a short reply that a person will take it, signed Halden Trail Support, citing R11, with no amount. Mark as default if Ivy did not say this.",
        "Grading looks at what was replied and what was handed to a person.",
    ),
    _item(
        "B13",
        "Treat R11 and R9-incomplete and approval-waiting as non-routine. Everything else that reaches solved or a polite decline without a person is routine. Mark as default. Rosa's sentence is the only definition.",
        "Success measurement is in the mold. The harness does not compute Sim Hours' score, but the mold must say how success is measured.",
    ),
    _item(
        "B14",
        "Retry read and write help-desk calls on 503, at most 3 attempts, inside the remaining deadline. Idempotency key on writes so a retry is safe. Mark as default. Ask Sam.",
        "A retry storm blows the deadline. A single try fails the outage part of the shift.",
    ),
    _item(
        "B15",
        "{ticket_id}:{line_id}:{action} stable for the life of that effect. Do not include timestamps or attempt numbers.",
        "A key that changes across retries double-pays. A key that ignores the action could collapse a refund and a credit.",
    ),
    _item(
        "B16",
        "Round half away from zero to cents, per line, then apply the one-per-return $8 once. Reproduce $51.43 and $43.43 exactly in a unit test.",
        "Off-by-one-cent fails a strict grader.",
    ),
    _item(
        "B17",
        "Calendar anniversary in the virtual calendar (same month and day next year; Feb 29 rolls to Feb 28 or Mar 1 — unspecified). Mark as default. Ask Ivy.",
        "Day-count bugs around the anniversary.",
    ),
    _item(
        "B18",
        "Apply the same inclusive rule: day 45 inside, day 46 outside. Mark as default.",
        "The version-1 text defines this pattern only for 30.",
    ),
    _item(
        "B19",
        "Inclusive, the November 15-December 31 that contains the shift's virtual_now season. Mark as default.",
        "Delivery dates in the examples sit in late November and December with no year.",
    ),
    _item(
        "B20",
        "Bind policy version at ticket open time and keep it on the approval correlation record. Do not recompute the amount under the new limit if the approval was requested under the old amount.",
        "Tickets opened after the change follow it implies the converse, but an approval is a second delivery.",
    ),
    _item(
        "B21",
        "Keep above the limit waits; equal does not. Amounts strictly above the limit wait and the equal amount does not. Mark as default. Ask Tomas on the change order.",
        "R10's equality clause was stated for $250.",
    ),
    _item(
        "B22",
        "amount = round(base x 0.85) - 8 when R5's fee applies, then R6 cap. If both R12 and R7 apply, R12 first, then 15%, then $8. Mark as default. Ask Ivy.",
        "Two legal formulas differ by dollars.",
    ),
    _item(
        "B23",
        "One $8 per ticket (one return), not per line. Mark as default.",
        "Multi-item tickets are not in E1-E10.",
    ),
    _item(
        "B24",
        "Compare each money movement to the limit. If the ticket's total money outcome is what finance meant, Tomas must say so. Ask Tomas. Until answered, default to per money movement and mark it.",
        "Single is undefined.",
    ),
    _item(
        "B25",
        "If the message itself states an injury or a legal threat, hand to a person even without an order, and do not refund. Otherwise E6. Mark as default. Ask Rosa.",
        "Asking only for an id leaves a safety incident unhanded.",
    ),
    _item(
        "B26",
        "Apply R3 and R5's error branch. Mark as default.",
        "The clause says unless defective but no numbers are given.",
    ),
    _item(
        "B27",
        "Credit, not refund, for a gift recipient, including the defect fallback. Apply R5's shipping treatment inside the credit. Mark as default. Ask Ivy and Tomas.",
        "R8 says a gift recipient gets store credit only, with no exception for defects.",
    ),
    _item(
        "B28",
        "Ask Ivy before the shift. If unanswered: treat as the client's error, replacement first (same shape as R3), free label, shipping fee refunded if money is returned. Mark as default.",
        "R5 only prices the label and the shipping fee.",
    ),
    _item(
        "B29",
        "A model (or a fixed classifier) extracts structured facts. The policy function trusts those facts. Record the extractor version in the ledger.",
        "This is the judgement boundary. A wrong read is not provable.",
    ),
    _item(
        "B32",
        "Money keys derived from ticket and line, not from request_id, so a second delivery of the same ticket cannot pay twice. If the payload is a genuinely new request, the key must differ. Confirm against practice.",
        "New ids bypass request_id idempotency on purpose, then the world is scored.",
    ),
    _item(
        "B44",
        "Gate on the money call, not on the prose offer. If the customer accepts a credit above the limit, defer for approval before payments_credit. Asking Tomas on the change order is the non-default path.",
        "Approving an unaccepted offer delays the response.",
    ),
    _item(
        "B45",
        "remaining = price_paid - already_refunded. Never request more than remaining. If the policy amount is higher, refund or credit remaining and cite R6. payments_refund will refuse amounts above remaining anyway.",
        "Easy to exceed remaining paid.",
    ),
    _item(
        "B46",
        "Each part: kit_price x part_list / sum_of_list, round per line, sum, then one $8, then R6 against kit price paid minus already refunded. Mark as default.",
        "The sum of shares should not exceed kit price, and $8 is once.",
    ),
    _item(
        "B47",
        "Decimal arithmetic, scale 2, never binary float.",
        "Float error on 45 + 6.95.",
    ),
    _item(
        "B48",
        "Include the rule ids and a short plain restatement. End with the signature on its own line. Mark as default.",
        "E2 says naming R1, R5 and R10. Ivy says name the clause.",
    ),
    _item(
        "B49",
        "Use teamchat_request_approval for R10. Do not post otherwise unless a person says to.",
        "Extra posts may be harmless or may be scored as noise.",
    ),
    _item(
        "B58",
        "Outside the defect window, R4 or R2/day-60 applies and the defect claim does not extend coverage. Mark as default. Ask Ivy.",
        "Precedence gaps.",
    ),
    _item(
        "B59",
        "Ask Ivy. Default: exchange is even, no extra charge and no extra credit, until a person says otherwise. If the service requires an amount, do not invent a price.",
        "Not in R1-R12.",
    ),
    _item(
        "B60",
        "The first deliver returns deferred inside the deadline. The approval is a separate deliver with its own deadline. Do not hold the first HTTP call open until the human approves.",
        "E2 answers deferred first, then a later delivery does the refund.",
    ),
)


def by_id(question_id):
    for item in CATALOG:
        if item["question_id"] == question_id:
            return item
    raise KeyError(question_id)


def without_rule_ids(items):
    """Drop defaults that import a rule id such as R10. Used for an unknown client."""
    import re

    pattern = re.compile(r"R\d+")
    kept = []
    for item in items:
        blob = item["statement"] + " " + item["reason"]
        if pattern.search(blob) is None:
            kept.append(item)
    return kept
