import json
import os
import tempfile
import unittest

from harness.discovery.catalog import CATALOG, by_id
from harness.discovery.change import question_count, write_change_mold
from harness.discovery.understanding import UnderstandingPlanner
from harness.discovery.mold_writer import SUCCESS_PHRASE, write_mold
from harness.discovery.question_plan import QUESTIONS, matched_questions
from harness.discovery.sufficiency import SLOTS, slot_decisions, sufficient
from harness.discovery.worker import run_discover
from harness.migrate import apply, connect
from harness.mold import read, store
from harness.questions import record
from harness.world.ask import ask
from harness.world.client import WorldClient


TOPICS = (
    "success",
    "what goes to a person",
    "R11",
    "approvals",
    "limits",
    "fees",
    "repeat refunds",
    "original payment method",
    "R5",
    "R6",
    "R10",
    "each return rule",
    "R1",
    "R2",
    "R3",
    "R4",
    "R7",
    "R8",
    "R9",
    "R12",
    "reply style",
    "systems",
    "errors",
    "retries",
)


class _Stub(object):
    def __init__(self, people):
        self.people = people
        self.calls = []

    def call(self, tool, args, token_kind):
        self.calls.append(tool)
        if tool == "view":
            return {
                "people": self.people,
                "virtual_now": "2026-06-01T08:00:00Z",
                "phase": "order",
            }
        if tool == "ask_person":
            return {"answer": "noted"}
        raise AssertionError(tool)


class DiscoveryWorkerTest(unittest.TestCase):
    def test_two_questions_then_enough_writes_one_mold(self):
        connection, path, product = _world(mcp_url="https://world.example/mcp")
        stub = _Stub(_people("rosa"))
        try:
            def planner(people, asked):
                if not asked:
                    return {
                        "questions": [
                            {"persona_id": "rosa", "question": "What is success?"},
                            {"persona_id": "ivy", "question": "What is a return rule?"},
                        ]
                    }
                return {"enough": True, "questions": []}

            result = run_discover(connection, "order-1", stub, planner)
            self.assertEqual(result["questions"], 2)
            self.assertEqual(stub.calls.count("ask_person"), 2)
            row = connection.execute(
                "SELECT version FROM mold_versions WHERE product_id = ?",
                (product,),
            ).fetchone()
            self.assertEqual(row["version"], "1")
            self.assertEqual(
                connection.execute(
                    "SELECT state FROM orders WHERE order_id = 'order-1'"
                ).fetchone()["state"],
                "building",
            )
            self.assertEqual(
                connection.execute(
                    "SELECT job_type FROM jobs WHERE job_type = 'build'"
                ).fetchone()["job_type"],
                "build",
            )
        finally:
            connection.close()
            os.unlink(path)

    def test_planner_that_never_says_enough_stops_at_sixty(self):
        connection, path, product = _world(mcp_url="https://world.example/mcp")
        stub = _Stub(_people("ada"))
        try:
            def planner(people, asked):
                return {
                    "questions": [
                        {
                            "persona_id": "ada",
                            "question": "What do you decide number %d?" % len(asked),
                        }
                    ]
                }

            result = run_discover(connection, "order-1", stub, planner)
            self.assertEqual(result["questions"], 60)
            self.assertEqual(stub.calls.count("ask_person"), 60)
            row = connection.execute(
                "SELECT version FROM mold_versions WHERE product_id = ?",
                (product,),
            ).fetchone()
            self.assertEqual(row["version"], "1")
        finally:
            connection.close()
            os.unlink(path)

    def test_http_url_does_not_call_view(self):
        connection, path, _product = _world(mcp_url="http://synthetic.example/mcp")
        stub = _Stub(_people("rosa"))
        try:
            result = run_discover(connection, "order-1", stub)
            self.assertFalse(result["view_called"])
            self.assertEqual(stub.calls, [])
        finally:
            connection.close()
            os.unlink(path)


class QuestionPlanTest(unittest.TestCase):
    def test_four_personas_cover_every_topic_within_500_characters(self):
        people = [
            {"id": "rosa"},
            {"id": "tomas"},
            {"id": "ivy"},
            {"id": "sam"},
        ]
        rendered = matched_questions(people)
        self.assertEqual(rendered, [dict(item) for item in QUESTIONS])
        blob = "\n".join(item["question"] for item in rendered)
        for topic in TOPICS:
            self.assertIn(topic, blob)
        for item in rendered:
            self.assertLessEqual(len(item["question"]), 500)
        self.assertNotIn("70%", blob)
        self.assertNotIn("172", blob)
        self.assertNotIn("43.43", blob)

    def test_other_personas_decline_and_the_understanding_plan_runs(self):
        people = [
            {"id": "ada", "display_name": "Ada"},
            {"id": "bo", "display_name": "Bo"},
        ]
        self.assertIsNone(matched_questions(people))
        selected = UnderstandingPlanner(lambda: [])(people, [])["questions"]
        self.assertEqual(
            sorted(set(item["persona_id"] for item in selected)),
            ["ada", "bo"],
        )


class MoldAndDefaultsTest(unittest.TestCase):
    def test_omitted_label_fee_is_the_b8_default(self):
        connection, path = _database()
        try:
            _product(connection, "product-1")
            fallback = by_id("B8")
            document = write_mold(
                "product-1",
                "1",
                "rules",
                "services",
                "success",
                [
                    {
                        "persona": "ivy",
                        "question": "What is a window?",
                        "answer": "Thirty days.",
                        "question_id": "B18",
                    }
                ],
                [fallback],
                connection,
            )
            fee = [
                item
                for item in document["decisions"]
                if item["question_id"] == "B8"
            ][0]
            self.assertTrue(fee["is_default"])
            self.assertEqual(fee["statement"], fallback["statement"])
        finally:
            connection.close()
            os.unlink(path)

    def test_full_answer_set_is_not_marked_default(self):
        connection, path = _database()
        try:
            _product(connection, "product-1")
            answers = [
                {
                    "persona": "ivy",
                    "question": item["question_id"],
                    "answer": "stated " + item["question_id"],
                    "question_id": item["question_id"],
                    "reason": "a person said so",
                }
                for item in CATALOG
            ]
            document = write_mold(
                "product-1",
                "1",
                "rules",
                "services",
                "success",
                answers,
                list(CATALOG),
                connection,
            )
            for item in document["decisions"]:
                self.assertFalse(item["is_default"])
        finally:
            connection.close()
            os.unlink(path)

    def test_rosa_success_sentence_is_kept_when_she_says_it(self):
        connection, path = _database()
        try:
            _product(connection, "product-1")
            document = write_mold(
                "product-1",
                "1",
                "rules",
                "services",
                "pending",
                [
                    {
                        "persona": "rosa",
                        "question": "What is success?",
                        "answer": "We need " + SUCCESS_PHRASE + ".",
                        "question_id": "B13",
                        "note_field": "kept",
                    }
                ],
                [by_id("B8")],
                connection,
            )
            self.assertIn(SUCCESS_PHRASE, document["success_measures"])
            rules = json.loads(document["rules"])
            self.assertEqual(rules["raw_answers"], [{"note_field": "kept"}])
        finally:
            connection.close()
            os.unlink(path)

    def test_discovery_fields_stay_fields_in_the_mold(self):
        connection, path = _database()
        try:
            _product(connection, "product-1")
            handed = json.dumps({"text": "rent bikes", "discovery": {"rounds": 3}})
            document = write_mold("product-1", "1", handed, "services", "pending", [],
                                  [by_id("B8")], connection)
            rules = json.loads(document["rules"])
            self.assertEqual(rules["text"], "rent bikes")
            self.assertEqual(rules["discovery"], {"rounds": 3})
            self.assertEqual(rules["raw_answers"], [])
        finally:
            connection.close()
            os.unlink(path)

    def test_unanswered_approval_equality_inserts_b21(self):
        connection, path = _database()
        try:
            _product(connection, "product-1")
            document = write_mold(
                "product-1",
                "1",
                "rules",
                "services",
                "success",
                [],
                [by_id("B21")],
                connection,
            )
            decision = document["decisions"][0]
            self.assertEqual(decision["question_id"], "B21")
            self.assertTrue(decision["is_default"])
            self.assertIn("above the limit waits", decision["statement"])
            self.assertIn("equal does not", decision["statement"])
            self.assertIn(
                "Amounts strictly above the limit wait and the equal amount does not",
                decision["statement"],
            )
        finally:
            connection.close()
            os.unlink(path)

    def test_stated_equality_rule_is_not_a_default(self):
        connection, path = _database()
        try:
            _product(connection, "product-1")
            document = write_mold(
                "product-1",
                "1",
                "rules",
                "services",
                "success",
                [
                    {
                        "persona": "tomas",
                        "question": "Does the equal amount wait?",
                        "answer": "Amounts strictly above the limit wait and the equal amount does not.",
                        "question_id": "B21",
                        "reason": "Tomas stated the equality rule",
                    }
                ],
                [by_id("B21")],
                connection,
            )
            decision = document["decisions"][0]
            self.assertEqual(decision["question_id"], "B21")
            self.assertFalse(decision["is_default"])
        finally:
            connection.close()
            os.unlink(path)

    def test_filled_slots_are_enough_before_sixty_questions(self):
        connection, path = _database()
        try:
            _product(connection, "product-1")
            answers = [
                {
                    "persona": "ivy",
                    "question": question_id,
                    "answer": "answered " + question_id,
                    "question_id": question_id,
                    "reason": "stated",
                }
                for _name, question_id in SLOTS
            ]
            document = write_mold(
                "product-1",
                "1",
                "rules",
                "services",
                "success",
                answers,
                list(CATALOG),
                connection,
            )
            self.assertTrue(sufficient(document))
            self.assertLess(len(answers), 60)
        finally:
            connection.close()
            os.unlink(path)

    def test_empty_answers_plus_defaults_fill_every_slot(self):
        connection, path = _database()
        try:
            _product(connection, "product-1")
            document = write_mold(
                "product-1",
                "1",
                "rules",
                "services",
                "success",
                [],
                list(CATALOG),
                connection,
            )
            self.assertTrue(sufficient(document))
            for _name, decision in slot_decisions(document):
                self.assertTrue(decision["is_default"])
            self.assertEqual(len(slot_decisions(document)), len(SLOTS))
        finally:
            connection.close()
            os.unlink(path)


class GenericDiscoveryTest(unittest.TestCase):
    def test_unknown_personas_are_asked_and_rule_ids_are_not_inserted(self):
        connection, path, _product = _world(mcp_url="https://world.example/mcp")
        stub = _Stub(
            [
                {"id": "ada", "display_name": "Ada", "role": "a", "suggested_questions": []},
                {"id": "bo", "display_name": "Bo", "role": "b", "suggested_questions": []},
            ]
        )
        try:
            run_discover(connection, "order-1", stub)
            document = read(_product_id(connection), "1", connection)
            blob = json.dumps(document)
            self.assertIn("ada", blob)
            self.assertIn("bo", blob)
            self.assertNotIn("R10", blob)
            asked = [item["persona"] for item in document["answers"]]
            self.assertIn("ada", asked)
            self.assertIn("bo", asked)
        finally:
            connection.close()
            os.unlink(path)


class ChangeBudgetTest(unittest.TestCase):
    def test_change_order_counter_starts_at_zero(self):
        connection, path = _database()
        client = WorldClient(
            "https://world.example/mcp",
            "factory-token",
            "app-token",
            lambda url, token, tool, args: {"answer": "noted"},
        )
        try:
            for index in range(60):
                record("order-first", "rosa", "q%d" % index, "a", connection)
            self.assertEqual(question_count("order-change", connection), 0)
            ask(client, connection, "order-change", "rosa", "What changed?")
            self.assertEqual(question_count("order-change", connection), 1)
            self.assertEqual(question_count("order-first", connection), 60)
        finally:
            connection.close()
            os.unlink(path)

    def test_version_two_keeps_unmentioned_rules_and_links_version_one(self):
        connection, path = _database()
        try:
            _product(connection, "product-1")
            kept = "Windows follow the answered day count."
            store(
                "product-1",
                "1",
                "version one rules",
                "services",
                "success",
                [
                    {
                        "statement": kept,
                        "reason": "a person said so",
                        "is_default": False,
                        "question_id": "B18",
                    }
                ],
                [
                    {
                        "persona": "ivy",
                        "question": "What is the window?",
                        "answer": kept,
                    }
                ],
                connection,
            )
            write_change_mold(
                connection,
                "product-1",
                "1",
                "2",
                "The approval limit changes. Everything else stays the same.",
            )
            current = read("product-1", "2", connection)
            previous = read("product-1", "1", connection)
            rules = json.loads(current["rules"])
            self.assertEqual(rules["previous_version"], "1")
            statements = [item["statement"] for item in current["decisions"]]
            self.assertIn(kept, statements)
            b36 = [
                item for item in current["decisions"] if item["question_id"] == "B36"
            ][0]
            self.assertTrue(b36["is_default"])
            self.assertIn("Everything else stays the same", b36["statement"])
            self.assertIn(kept, [item["statement"] for item in previous["decisions"]])
        finally:
            connection.close()
            os.unlink(path)


def _database():
    handle = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
    handle.close()
    connection = connect(handle.name)
    apply(connection)
    return connection, handle.name


def _product(connection, product_id):
    connection.execute(
        "INSERT INTO products (product_id, client_name) VALUES (?, 'Example Goods')",
        (product_id,),
    )
    connection.commit()


def _world(mcp_url):
    connection, path = _database()
    connection.execute(
        "INSERT INTO runs (run_id, factory_token, app_token, expires_at, mcp_url, virtual_now) "
        "VALUES ('run-1', 'factory-token', 'app-token', '2026-12-31T00:00:00Z', ?, "
        "'2026-01-01T00:00:00Z')",
        (mcp_url,),
    )
    connection.execute(
        "INSERT INTO products (product_id, client_name) VALUES ('product-1', 'Example Goods')"
    )
    connection.execute(
        "INSERT INTO orders (order_id, run_id, product_id, state, request_text) "
        "VALUES ('order-1', 'run-1', 'product-1', 'queued', 'We want a returns desk.')"
    )
    connection.commit()
    return connection, path, "product-1"


def _people(persona_id):
    return [
        {
            "id": persona_id,
            "display_name": persona_id,
            "role": "person",
            "suggested_questions": [],
        }
    ]


def _product_id(connection):
    return connection.execute("SELECT product_id FROM products").fetchone()["product_id"]


if __name__ == "__main__":
    unittest.main()
