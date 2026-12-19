"""Discovery keeps asking until the business is understood well enough to build.

The fake people answer only the topics a question names, as the world's
people do. The fake assessor plays the model: it lists what was learned,
asks about each topic still unknown, and says enough when none is left.
"""

import json
import os
import tempfile
import unittest

from harness.discovery.understanding import (
    CORE,
    PiAssessor,
    UnderstandingPlanner,
    changing_tools,
    hinted_topics,
    parse_understanding,
    role_group,
    rule_numbers,
    tool_question,
    uninformative,
)
from harness.discovery.worker import run_discover
from harness.migrate import apply, connect

PEOPLE = [
    {"id": "mara", "role": "Operations lead", "suggested_questions": ["How do you measure success?"]},
    {"id": "otto", "role": "Finance", "suggested_questions": []},
    {"id": "jun", "role": "Rentals team lead", "suggested_questions": []},
    {"id": "dev", "role": "IT", "suggested_questions": []},
]

KNOWLEDGE = {
    "mara": [
        ("success", ("success", "measure"), "70% of routine tickets closed without us."),
        ("R9", ("person", "injur"), "R9: escalate injuries, legal threats and disputes."),
    ],
    "otto": [
        ("R7", ("approv", "limit"), "R7: above $200 waits for approval."),
        ("R2", ("late", "per day"), "R2: $15 per late day from the deposit."),
        ("R6", ("member",), "R6: members get the first late day free."),
    ],
    "jun": [
        ("R1", ("rules",), "R1: on time and undamaged gets the deposit back. R3: minor damage keeps 20%."),
        ("R8", ("identif",), "R8: a booking number or a matching email."),
        ("style", ("reply", "signed"), "Short replies, signed Ridgeline Rentals Support."),
    ],
    "dev": [
        ("hint", ("system", "tool"), "Ask me about our units, errors or retries."),
        ("units", ("units",), "Amounts are integer cents."),
        ("errors", ("error", "503"), "Retry a 503 with the same key."),
    ],
}

# What a model would ask about each topic a first round leaves unknown.
MODEL_QUESTIONS = {
    "R2": ("otto", "How are late returns charged, per day?"),
    "R6": ("otto", "Do members get anything different on late returns?"),
}

RENTAL_TOOLS = json.dumps({"tools": [
    {"name": "desk_get_ticket", "arguments": ["ticket_id"]},
    {"name": "desk_reply", "arguments": ["idempotency_key", "message", "ticket_id"]},
    {"name": "bookings_get", "arguments": ["booking_id"]},
    {"name": "pay_release_deposit", "arguments": ["amount_cents", "booking_id", "idempotency_key"]},
    {"name": "chat_request_approval", "arguments": ["amount_cents", "channel", "idempotency_key", "summary"]},
]})

CALENDAR_TOOLS = json.dumps({"tools": [
    {"name": "calendar_find_slots", "arguments": ["day"]},
    {"name": "calendar_book", "arguments": ["idempotency_key", "slot_id", "customer_id"]},
    {"name": "calendar_reschedule", "arguments": ["idempotency_key", "booking_id", "slot_id"]},
    {"name": "inbox_reply", "arguments": ["idempotency_key", "message", "thread_id"]},
]})


def answer(persona, question):
    lowered = question.lower()
    found = [(topic, text) for topic, words, text in KNOWLEDGE.get(persona, []) if any(w in lowered for w in words)]
    if not found:
        return "I'm not sure what you need. Could you ask about something specific?", []
    return " ".join(text for _t, text in found), [topic for topic, _t in found]


class FakeModel(object):
    def __init__(self):
        self.contexts = []

    def __call__(self, context):
        self.contexts.append(context)
        heard = " ".join(row["answer"] for row in context["answers"])
        understood = [{"fact": topic, "source": "answers"} for topic in MODEL_QUESTIONS if topic in heard]
        open_questions = [
            {"persona_id": who, "question": question, "why": "unknown"}
            for topic, (who, question) in MODEL_QUESTIONS.items() if topic not in heard
        ]
        return {"understood": understood, "open_questions": open_questions,
                "enough": not open_questions, "reason": "all rules known" if not open_questions else "gaps"}


def discover(people=PEOPLE, services=RENTAL_TOOLS, assess=None, cap=60):
    rows, covered = [], set()
    planner = UnderstandingPlanner(lambda: list(rows), request="rental desk", services=services,
                                   assess=assess, cap=cap)
    while len(rows) < cap:
        step = planner(people, [{"persona_id": r["persona_id"], "question": r["question"]} for r in rows])
        batch = step.get("questions") or []
        if not batch:
            break
        for item in batch:
            text, topics = answer(item["persona_id"], item["question"])
            covered.update(topics)
            rows.append({"persona_id": item["persona_id"], "question": item["question"], "answer": text})
    planner.finish(len(rows))
    return planner, rows, covered


class HelpersTest(unittest.TestCase):
    def test_roles_map_to_groups(self):
        self.assertEqual([role_group(p) for p in PEOPLE], ["ops", "finance", "support", "it"])
        cases = {
            "Head of customer operations": "ops",
            "Store manager": "ops",
            "Account manager": "sales",
            "Customer success manager": "support",
            "Front desk manager": "scheduling",
            "Booking coordinator": "scheduling",
            "Warehouse lead": "logistics",
            "Compliance officer": "legal",
            "Data protection officer": "security",
            "Field service technician": "quality",
            "Head of finance": "finance",
            "Head of IT": "it",
            "HR business partner": "hr",
            "Product designer": "product",
        }
        for role, group in cases.items():
            self.assertEqual(role_group({"role": role}), group, role)
        self.assertIsNone(role_group({"role": "Volunteer"}))
        self.assertIsNone(role_group({}))

    def test_tools_go_to_the_group_that_runs_them(self):
        people = [
            {"id": "wes", "role": "Warehouse lead"},
            {"id": "fay", "role": "Front desk manager"},
            {"id": "fin", "role": "Finance"},
            {"id": "sue", "role": "Support agent"},
        ]
        services = json.dumps({"tools": [
            {"name": "shipping_create_label", "arguments": ["idempotency_key", "order_id"]},
            {"name": "calendar_book", "arguments": ["idempotency_key", "slot_id"]},
            {"name": "pay_refund", "arguments": ["idempotency_key", "amount"]},
        ]})
        # A cap with room for every asker: this checks routing, not the round-1 trim.
        batch = UnderstandingPlanner(lambda: [], services=services, cap=100)(people, [])["questions"]
        by_question = {}
        for item in batch:
            by_question.setdefault(item["question"], []).append(item["persona_id"])
        self.assertEqual(by_question[tool_question("shipping_create_label")], ["wes", "sue"])
        self.assertEqual(by_question[tool_question("calendar_book")], ["fay", "sue"])
        self.assertEqual(by_question[tool_question("pay_refund")], ["fin"])

    def test_unsure_hints_and_rule_numbers_are_read(self):
        self.assertTrue(uninformative("I'm not sure what you need."))
        self.assertFalse(uninformative("R2: $15 per late day."))
        self.assertEqual(hinted_topics("Ask me about our systems, errors, approvals or retries."),
                         ["systems", "errors", "approvals", "retries"])
        self.assertEqual(rule_numbers(["R1: x. R3: y", "R10 z", "WR2 no"]), {1, 3, 10})

    def test_only_tools_that_change_something_get_a_question(self):
        self.assertEqual(changing_tools(RENTAL_TOOLS), ["desk_reply", "pay_release_deposit", "chat_request_approval"])
        self.assertIn("release deposit", tool_question("pay_release_deposit"))

    def test_the_model_file_is_read_leniently(self):
        parsed = parse_understanding('note\n{"understood": [], "open_questions": [{"persona_id": "a", '
                                     '"question": "q"}], "enough": false}')
        self.assertEqual(parsed["open_questions"][0]["question"], "q")
        self.assertIsNone(parse_understanding("no json here"))
        self.assertFalse(parse_understanding('{"enough": "yes"}')["enough"])


class FirstRoundTest(unittest.TestCase):
    def test_core_questions_go_to_the_role_that_fits(self):
        batch = UnderstandingPlanner(lambda: [], services=RENTAL_TOOLS)(PEOPLE, [])["questions"]
        asked = {(item["persona_id"], item["question"]) for item in batch}
        self.assertIn(("mara", "How do you measure success?"), asked)
        errors = [q for a, _g, q in CORE if a == "errors"][0]
        self.assertEqual([p for p, q in asked if q == errors], ["dev"])
        self.assertIn(("otto", tool_question("pay_release_deposit")), asked)

    def test_a_client_without_money_tools_gets_no_money_questions(self):
        batch = UnderstandingPlanner(lambda: [], services=CALENDAR_TOOLS)(PEOPLE, [])["questions"]
        text = " ".join(item["question"] for item in batch).lower()
        for word in ("refund", "deposit", "fee", "store credit"):
            self.assertNotIn(word, text)
        for tool in ("calendar_book", "calendar_reschedule", "inbox_reply"):
            self.assertIn(tool, text)
        self.assertNotIn("calendar_find_slots", text)


    def test_round_one_uses_at_most_half_the_cap(self):
        many = json.dumps({"tools": [{"name": "pay_action_%d" % n, "arguments": ["idempotency_key"]}
                                     for n in range(40)]})
        batch = UnderstandingPlanner(lambda: [], services=many, cap=60)(PEOPLE, [])["questions"]
        self.assertEqual(len(batch), 30)

    def test_a_question_nobody_fits_goes_to_two_people_not_everyone(self):
        people = [{"id": "a", "role": "Workshop manager"}, {"id": "b", "role": "Parts lead"},
                  {"id": "c", "role": "Billing"}, {"id": "d", "role": "IT"}, {"id": "e", "role": "Compliance"}]
        batch = UnderstandingPlanner(lambda: [])(people, [])["questions"]
        success = [q for a, _g, q in CORE if a == "success"][0]
        askers = [item["persona_id"] for item in batch if item["question"] == success]
        self.assertEqual(len(askers), 2)
        self.assertNotIn("d", askers)


class LoopTest(unittest.TestCase):
    def test_the_model_sees_the_real_results(self):
        model = FakeModel()
        planner = UnderstandingPlanner(lambda: [{"persona_id": "otto", "question": "q", "answer": "a"}],
                                       assess=model)
        planner.samples = {"bookings_get": [{"arguments": {"booking_id": "BK-1"},
                                             "result": {"booking": {"member": True}}}]}
        planner(PEOPLE, [])
        planner(PEOPLE, [{"persona_id": "otto", "question": "q"}])
        self.assertEqual(model.contexts[0]["samples"], planner.samples)

    def test_it_keeps_asking_until_the_model_says_enough(self):
        model = FakeModel()
        planner, rows, covered = discover(assess=model)
        everything = {topic for items in KNOWLEDGE.values() for topic, _w, _a in items}
        self.assertEqual(sorted(everything - covered), [])
        self.assertEqual(planner.stopped_because, "understood enough to build")
        self.assertTrue(planner.understanding["enough"])
        self.assertIn(("otto", "How are late returns charged, per day?"),
                      {(r["persona_id"], r["question"]) for r in rows})
        self.assertTrue(all("answers" in context and "tools" in context for context in model.contexts))
        people = model.contexts[0]["people"]
        self.assertEqual([(p["id"], p["role"], p["group"]) for p in people][:2],
                         [("mara", "Operations lead", "ops"), ("otto", "Finance", "finance")])

    def test_without_a_model_follow_ups_come_from_the_answers(self):
        planner, rows, _covered = discover(assess=None)
        asked = {(r["persona_id"], r["question"]) for r in rows}
        self.assertIn(("dev", "What should the app know about retries?"), asked)
        self.assertIn("R2 ", " ".join(r["question"] for r in rows))
        self.assertIn(planner.stopped_because, ("nothing new to ask", "round limit reached"))

    def test_a_failing_model_does_not_end_discovery(self):
        def broken(context):
            raise RuntimeError("model down")

        planner, rows, _covered = discover(assess=broken)
        self.assertGreater(len(rows), len(PEOPLE))
        self.assertIsNone(planner.understanding)

    def test_the_cap_is_respected_and_no_question_repeats(self):
        planner, rows, _covered = discover(assess=FakeModel(), cap=12)
        self.assertEqual(len(rows), 12)
        self.assertEqual(planner.stopped_because, "question cap reached")
        _planner, rows, _covered = discover(assess=FakeModel())
        self.assertEqual(len({(r["persona_id"], r["question"]) for r in rows}), len(rows))

    def test_questions_for_unknown_people_are_dropped(self):
        def model(context):
            return {"understood": [], "open_questions": [{"persona_id": "nobody", "question": "Who?"}],
                    "enough": False, "reason": ""}

        _planner, rows, _covered = discover(assess=model)
        self.assertNotIn("nobody", {r["persona_id"] for r in rows})


class PiAssessorTest(unittest.TestCase):
    def test_it_writes_the_context_and_reads_the_understanding(self):
        folder = tempfile.mkdtemp()
        seen = {}

        def run_child(product_id, stage, checkout, environ=None, timeout=0, prompt=""):
            with open(os.path.join(checkout, "discovery", "context.json")) as handle:
                seen["context"] = json.loads(handle.read())
            seen["prompt"] = prompt
            with open(os.path.join(checkout, "discovery", "understanding.json"), "w") as handle:
                handle.write(json.dumps({"understood": [{"fact": "R1", "source": "jun"}],
                                         "open_questions": [], "enough": True, "reason": "done"}))
            return {"outcome": "0"}

        result = PiAssessor(folder, run_child=run_child)({"request": "rental desk", "answers": []})
        self.assertTrue(result["enough"])
        self.assertEqual(seen["context"]["request"], "rental desk")
        self.assertIn("understanding.json", seen["prompt"])

    def test_no_file_means_no_understanding(self):
        result = PiAssessor(tempfile.mkdtemp(), run_child=lambda *a, **k: {"outcome": "1", "error": "x"})({})
        self.assertIsNone(result)


class _People(object):
    """A world stub whose view lists the four rental people and whose people answer by topic."""

    def __init__(self):
        self.asked = []

    def call(self, tool, args, token_kind):
        if tool == "view":
            return {"ok": True, "data": {"personas": PEOPLE, "scenario": {"brief": "A rental desk."},
                                         "run": {"clock_origin": "2027-03-13T15:00:00Z", "phase": {"id": "order"}}}}
        if tool == "ask_person":
            self.asked.append(args)
            return {"ok": True, "data": {"answer": answer(args["persona_id"], args["question"])[0]}}
        raise AssertionError(tool)


class WorkerTest(unittest.TestCase):
    def test_discovery_writes_the_understanding_into_the_mold(self):
        handle = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
        handle.close()
        connection = connect(handle.name)
        try:
            apply(connection)
            connection.execute(
                "INSERT INTO runs (run_id, factory_token, app_token, expires_at, mcp_url, virtual_now) "
                "VALUES ('run-1', 'f', 'a', '2027-12-31T00:00:00Z', 'https://world.example/mcp', "
                "'2027-03-13T15:00:00Z')")
            connection.execute("INSERT INTO products (product_id, client_name) VALUES ('p-1', 'Ridgeline')")
            connection.execute(
                "INSERT INTO orders (order_id, run_id, product_id, state, request_text) "
                "VALUES ('o-1', 'run-1', 'p-1', 'queued', 'We rent outdoor gear.')")
            connection.commit()
            world = _People()
            result = run_discover(connection, "o-1", world, services=RENTAL_TOOLS, assess=FakeModel())
            self.assertGreater(result["questions"], 10)
            rules = json.loads(connection.execute(
                "SELECT rules FROM mold_versions WHERE product_id = 'p-1'").fetchone()["rules"])
            discovery = rules["discovery"]
            self.assertEqual(discovery["stopped_because"], "understood enough to build")
            self.assertTrue(discovery["understanding"]["enough"])
        finally:
            connection.close()
            os.unlink(handle.name)


if __name__ == "__main__":
    unittest.main()
