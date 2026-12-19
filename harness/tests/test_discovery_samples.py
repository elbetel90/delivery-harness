"""Discovery reads real results from the read tools, and a new client's mold is its own."""

import json
import unittest

from harness.discovery.samples import app_tools, read_result, read_tools, sample_results, seed_values
from harness.discovery.worker import SAFE_DEFAULT, _gaps, client_decisions, client_success


def _tool(name, required, types=None):
    properties = {arg: {"type": (types or {}).get(arg, "string")} for arg in required}
    return {"name": name, "arguments": sorted(required), "required": list(required),
            "input_schema": {"type": "object", "properties": properties, "required": list(required)}}


SERVICES = json.dumps({"tools": [
    _tool("view", []), _tool("ask_person", ["persona_id", "question"]),
    _tool("desk_get_ticket", ["ticket_id"]),
    _tool("bookings_get", ["booking_id"]),
    _tool("bookings_history", ["customer_id", "days"], {"days": "integer"}),
    _tool("desk_reply", ["ticket_id", "message", "idempotency_key"]),
    _tool("pay_refund", ["booking_id", "amount_cents", "idempotency_key"], {"amount_cents": "integer"}),
]})


def _wrapped(response, status="ok"):
    return {"ok": True, "error": None, "grade": None,
            "data": {"status": status, "replayed": False, "tool": "t", "response": response}}


class World(object):
    """The practice copy: one ticket, its booking and the customer's history."""

    def __init__(self):
        self.calls = []

    def call(self, name, arguments, kind):
        self.calls.append((name, arguments, kind))
        if name == "desk_get_ticket" and arguments == {"ticket_id": "RR-1001"}:
            return _wrapped({"ticket": {"id": "RR-1001", "customer_id": "rc-1", "booking_ref": "BK-7001",
                                        "state": "new"}})
        if name == "bookings_get" and arguments == {"booking_id": "BK-7001"}:
            return _wrapped({"booking": {"deposit_cents": 15000, "member": False}})
        if name == "bookings_history" and arguments.get("customer_id") == "rc-1":
            return _wrapped({"damage_claims": 0})
        return _wrapped({"error": "not_found"}, "error")


class SamplerTest(unittest.TestCase):
    def test_reads_follow_ids_from_the_brief_into_each_result(self):
        world = World()
        found = sample_results(world, SERVICES, ["The practice desk holds ticket RR-1001."])
        samples = found["samples"]
        self.assertEqual(samples["desk_get_ticket"][0]["result"]["ticket"]["booking_ref"], "BK-7001")
        self.assertEqual(samples["bookings_get"][0]["result"], {"booking": {"deposit_cents": 15000, "member": False}})
        self.assertEqual(samples["bookings_history"][0]["arguments"], {"customer_id": "rc-1", "days": 60})
        self.assertEqual(found["not_sampled"], [])

    def test_only_read_tools_are_called_and_only_with_the_factory_token(self):
        world = World()
        sample_results(world, SERVICES, ["ticket RR-1001"])
        names = {name for name, _args, _kind in world.calls}
        self.assertTrue(names <= {"desk_get_ticket", "bookings_get", "bookings_history"}, names)
        self.assertEqual({kind for _n, _a, kind in world.calls}, {"factory"})

    def test_without_any_id_nothing_is_sampled_and_the_tools_are_listed(self):
        found = sample_results(World(), SERVICES, ["no ids here"])
        self.assertEqual(found["samples"], {})
        self.assertIn("desk_get_ticket", found["not_sampled"])

    def test_the_budget_caps_the_calls(self):
        world = World()
        sample_results(world, SERVICES, ["AB-101 AB-102 AB-103 AB-104 AB-105"], budget=3)
        self.assertLessEqual(len(world.calls), 3)

    def test_factory_tools_are_not_the_apps(self):
        names = [tool["name"] for tool in app_tools(SERVICES)]
        self.assertNotIn("view", names)
        self.assertNotIn("ask_person", names)
        self.assertEqual([tool["name"] for tool in read_tools(SERVICES)],
                         ["desk_get_ticket", "bookings_get", "bookings_history"])

    def test_seeds_and_result_forms(self):
        self.assertEqual(seed_values(["Ticket TK-101, order HO-101, avery@example.com"]),
                         {"id": ["TK-101", "HO-101"], "email": ["avery@example.com"]})
        self.assertEqual(read_result(_wrapped({"a": 1})), (True, {"a": 1}))
        self.assertFalse(read_result(_wrapped({"error": "order_unknown"}, "error"))[0])
        self.assertFalse(read_result({"ok": False, "error": {"code": "x"}, "data": None})[0])


UNDERSTANDING = {
    "understood": [{"fact": "R2: a late return costs $15 a day.", "source": "otto"},
                   {"fact": "Success is 70% of routine tickets closed.", "source": "mara"}],
    "open_questions": [{"persona_id": "jun", "question": "Which field marks a member?", "why": "R6"}],
}


class ClientMoldTest(unittest.TestCase):
    def test_decisions_are_the_clients_facts_and_open_questions(self):
        decisions = client_decisions(UNDERSTANDING, [])
        self.assertEqual(decisions[0], {"question_id": "U1", "statement": "R2: a late return costs $15 a day.",
                                        "reason": "stated by otto", "is_default": False})
        self.assertTrue(decisions[2]["is_default"])
        self.assertIn("Which field marks a member?", decisions[2]["statement"])
        self.assertIn(SAFE_DEFAULT, decisions[2]["statement"])
        text = json.dumps(decisions)
        for halden in ("$8", "Tomas", "waiting_on_customer", "SHIP"):
            self.assertNotIn(halden, text)

    def test_an_open_question_carries_the_models_reading_when_it_has_one(self):
        understanding = {"understood": [], "open_questions": [
            {"persona_id": "otto", "question": "Charge the fee or release less?", "why": "R2",
             "default": "Release the deposit less $15 a day."}]}
        statement = client_decisions(understanding, [])[0]["statement"]
        self.assertIn("Release the deposit less $15 a day.", statement)
        self.assertNotIn(SAFE_DEFAULT, statement)

    def test_without_an_understanding_the_informative_answers_are_the_decisions(self):
        answers = [{"persona_id": "otto", "question": "Fees?", "answer": "$15 a day late."},
                   {"persona_id": "dev", "question": "Fees?", "answer": "I'm not sure, ask Otto."}]
        decisions = client_decisions(None, answers)
        self.assertEqual([item["statement"] for item in decisions], ["$15 a day late."])

    def test_success_comes_from_the_client(self):
        self.assertEqual(client_success(UNDERSTANDING, []), "Success is 70% of routine tickets closed.")
        answers = [{"persona_id": "mara", "question": "What does success look like?", "answer": "80% closed."}]
        self.assertEqual(client_success(None, answers), "80% closed.")
        self.assertIsNone(client_success(None, []))

    def test_gaps_name_open_questions_and_unsampled_tools(self):
        gaps = _gaps(UNDERSTANDING, {"not_sampled": ["chat_get_approval"]})
        self.assertEqual(gaps[0], "Which field marks a member?")
        self.assertIn("chat_get_approval", gaps[1])


if __name__ == "__main__":
    unittest.main()
