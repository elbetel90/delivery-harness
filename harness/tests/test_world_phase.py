import os
import tempfile
import unittest

from harness.front_door.submit_order import submit_order
from harness.migrate import apply, connect
from harness.questions import count, record
from harness.world.ask import FILL_DEFAULTS, ask
from harness.world.client import WorldClient, WorldError
from harness.world.practice import practice_reset
from harness.world.release import mark_build_complete, report_change_live
from harness.world.view import apply_view, stored_document


class _Transport(object):
    def __init__(self):
        self.calls = []

    def __call__(self, url, token, tool, args):
        self.calls.append(
            {"url": url, "token": token, "tool": tool, "args": args}
        )
        return {"answer": "noted", "ok": True}


def _client(url="https://world.example/mcp", transport=None):
    transport = transport if transport is not None else _Transport()
    client = WorldClient(url, "factory-token", "app-token", transport)
    return client, transport


class WorldClientTest(unittest.TestCase):
    def test_app_token_refuses_ask_person_before_the_network(self):
        client, transport = _client()
        with self.assertRaises(WorldError):
            client.call("ask_person", {"persona_id": "rosa", "question": "What?"}, "app")
        self.assertEqual(transport.calls, [])

    def test_factory_token_is_attached_for_view(self):
        client, transport = _client()
        client.call("view", {}, "factory")
        self.assertEqual(len(transport.calls), 1)
        self.assertEqual(transport.calls[0]["token"], "factory-token")
        self.assertEqual(transport.calls[0]["tool"], "view")

    def test_non_https_url_throws_before_the_network(self):
        client, transport = _client("http://synthetic.example/mcp")
        with self.assertRaises(WorldError):
            client.call("view", {}, "factory")
        self.assertEqual(transport.calls, [])

    def test_factory_token_is_refused_for_checkout_and_the_app(self):
        client, transport = _client()
        with self.assertRaises(WorldError):
            client.release_token("factory", "checkout")
        with self.assertRaises(WorldError):
            client.release_token("factory", "app")
        self.assertEqual(client.release_token("app", "app"), "app-token")
        self.assertEqual(transport.calls, [])

    def test_submit_order_stores_world_fields_and_not_webhook_secrets(self):
        connection, path = _database()
        try:
            submit_order(
                {
                    "order_id": "order-1",
                    "run_id": "run-1",
                    "kind": "new_product",
                    "client_name": "Example Goods",
                    "request_text": "We want a returns desk.",
                    "world": {
                        "mcp_url": "https://world.example/mcp",
                        "factory_token": "factory-token-value",
                        "app_token": "app-token-value",
                        "expires_at": "2026-12-31T00:00:00Z",
                        "webhook_secret": "whsec-not-stored",
                        "inbound_url": "https://hooks.example/not-stored",
                        "inbound_secret": "whsec-inbound-not-stored",
                    },
                    "virtual_now": "2026-01-01T00:00:00Z",
                },
                connection,
            )
            row = connection.execute("SELECT * FROM runs WHERE run_id = 'run-1'").fetchone()
            self.assertEqual(row["mcp_url"], "https://world.example/mcp")
            self.assertEqual(row["factory_token"], "factory-token-value")
            self.assertEqual(row["app_token"], "app-token-value")
            self.assertEqual(row["expires_at"], "2026-12-31T00:00:00Z")
            blob = " ".join("" if value is None else str(value) for value in tuple(row))
            self.assertNotIn("whsec-not-stored", blob)
            self.assertNotIn("whsec-inbound-not-stored", blob)
            self.assertNotIn("https://hooks.example/not-stored", blob)
        finally:
            connection.close()
            os.unlink(path)


class ViewApplyTest(unittest.TestCase):
    def test_two_people_update_virtual_now_and_keep_their_fields(self):
        connection, path = _database()
        try:
            _run(connection, "https://world.example/mcp")
            payload = {
                "virtual_now": "2026-06-01T08:00:00Z",
                "phase": "order",
                "brief": "returns desk",
                "people": [
                    {
                        "id": "one",
                        "display_name": "One Person",
                        "role": "lead",
                        "suggested_questions": ["What is success?"],
                    },
                    {
                        "id": "two",
                        "display_name": "Two Person",
                        "role": "finance",
                        "suggested_questions": ["What is the limit?"],
                    },
                ],
            }
            listed = apply_view(connection, "run-1", payload)
            self.assertEqual(
                [(person["id"], person["display_name"]) for person in listed],
                [("one", "One Person"), ("two", "Two Person")],
            )
            stored = stored_document(connection, "run-1")
            self.assertEqual(stored["virtual_now"], "2026-06-01T08:00:00Z")
            self.assertEqual(stored["document"]["people"][0]["role"], "lead")
            self.assertEqual(
                stored["document"]["people"][1]["suggested_questions"],
                ["What is the limit?"],
            )
        finally:
            connection.close()
            os.unlink(path)

    def test_missing_brief_does_not_crash(self):
        connection, path = _database()
        try:
            _run(connection, "https://world.example/mcp")
            listed = apply_view(
                connection,
                "run-1",
                {
                    "virtual_now": "2026-06-02T08:00:00Z",
                    "phase": "order",
                    "people": [
                        {
                            "id": "ada",
                            "display_name": "Ada",
                            "role": "lead",
                            "suggested_questions": [],
                        }
                    ],
                },
            )
            self.assertEqual(listed[0]["id"], "ada")
            stored = stored_document(connection, "run-1")
            self.assertIsNone(stored["document"]["brief"])
            self.assertFalse(hasattr(apply_view, "read_brief"))
        finally:
            connection.close()
            os.unlink(path)


class AskGuardTest(unittest.TestCase):
    def test_five_hundred_characters_is_sent(self):
        connection, path = _database()
        client, transport = _client()
        try:
            question = "q" * 500
            ask(client, connection, "order-1", "rosa", question)
            self.assertEqual(count("order-1", connection), 1)
            self.assertEqual(len(transport.calls), 1)
            self.assertEqual(transport.calls[0]["args"]["question"], question)
        finally:
            connection.close()
            os.unlink(path)

    def test_five_hundred_one_characters_does_not_send(self):
        connection, path = _database()
        client, transport = _client()
        try:
            with self.assertRaises(ValueError):
                ask(client, connection, "order-1", "rosa", "q" * 501)
            self.assertEqual(count("order-1", connection), 0)
            self.assertEqual(transport.calls, [])
        finally:
            connection.close()
            os.unlink(path)

    def test_sixtieth_question_is_sent(self):
        connection, path = _database()
        client, transport = _client()
        try:
            for index in range(59):
                record("order-1", "rosa", "q%d" % index, "a", connection)
            ask(client, connection, "order-1", "rosa", "the sixtieth question")
            self.assertEqual(count("order-1", connection), 60)
            self.assertEqual(len(transport.calls), 1)
        finally:
            connection.close()
            os.unlink(path)

    def test_sixty_first_tells_the_worker_to_fill_defaults(self):
        connection, path = _database()
        client, transport = _client()
        try:
            for index in range(60):
                record("order-1", "rosa", "q%d" % index, "a", connection)
            with self.assertRaises(ValueError) as caught:
                ask(client, connection, "order-1", "rosa", "one more")
            self.assertIn("fill defaults", str(caught.exception))
            self.assertIn(FILL_DEFAULTS, str(caught.exception))
            self.assertEqual(count("order-1", connection), 60)
            self.assertEqual(transport.calls, [])
        finally:
            connection.close()
            os.unlink(path)


class PracticeAndReleaseTest(unittest.TestCase):
    def test_practice_reset_uses_the_factory_token(self):
        client, transport = _client()
        practice_reset(client)
        self.assertEqual(transport.calls[0]["tool"], "practice_reset")
        self.assertEqual(transport.calls[0]["token"], "factory-token")

    def test_app_token_cannot_practice_reset(self):
        client, transport = _client()
        with self.assertRaises(WorldError):
            client.call("practice_reset", {}, "app")
        self.assertEqual(transport.calls, [])

    def test_missing_image_digest_is_omitted(self):
        client, transport = _client()
        mark_build_complete(
            client,
            "order-1",
            {
                "product_id": "product-1",
                "version": "1.0.0",
                "repo_url": "https://example.test/product",
                "commit_sha": "abc1234",
                "notes": "first",
            },
        )
        release = transport.calls[0]["args"]["release"]
        self.assertNotIn("image_digest", release)
        self.assertEqual(release["product_id"], "product-1")
        self.assertEqual(transport.calls[0]["token"], "factory-token")
        self.assertEqual(transport.calls[0]["tool"], "mark_build_complete")

    def test_change_report_body_has_three_fields(self):
        client, transport = _client()
        report_change_live(client, "order-change", "1.1.0", "abcdef1")
        body = transport.calls[0]["args"]
        self.assertEqual(
            sorted(body.keys()),
            ["commit_sha", "order_id", "version"],
        )
        self.assertEqual(body["order_id"], "order-change")
        self.assertEqual(body["version"], "1.1.0")
        self.assertEqual(body["commit_sha"], "abcdef1")
        self.assertEqual(transport.calls[0]["token"], "factory-token")


def _database():
    handle = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
    handle.close()
    connection = connect(handle.name)
    apply(connection)
    return connection, handle.name


def _run(connection, mcp_url):
    connection.execute(
        "INSERT INTO runs (run_id, factory_token, app_token, expires_at, mcp_url, virtual_now) "
        "VALUES ('run-1', 'factory-token', 'app-token', '2026-12-31T00:00:00Z', ?, "
        "'2026-01-01T00:00:00Z')",
        (mcp_url,),
    )
    connection.commit()


if __name__ == "__main__":
    unittest.main()
