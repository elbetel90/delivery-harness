import os
import tempfile
import threading
import time
import unittest

from harness.front_door.order_status import order_status
from harness.front_door.submit_order import submit_order
from harness.migrate import apply, connect
from harness.worker.run import run
from harness.orders import (
    B34,
    B34_DEFAULT,
    FAIL_FROM,
    FORWARD,
    ILLEGAL,
    NOT_FOUND,
    RETRY,
    STATES,
    transition,
)


def _order(**overrides):
    arguments = {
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
        },
        "virtual_now": "2026-01-01T00:00:00Z",
        "model_gateway": {"address": "https://gateway.example", "key": "gateway-key-value"},
    }
    arguments.update(overrides)
    return arguments


# Every forward step, failed from each state before live, and the retry.
LEGAL = list(FORWARD) + [(src, "failed") for src in FAIL_FROM] + list(RETRY)

# Jumps that stay refused. failed returns only to building.
ILLEGAL_EDGES = (
    ("queued", "building"),
    ("building", "discovering"),
    ("live", "failed"),
    ("discovering", "discovering"),
    ("failed", "queued"),
    ("failed", "discovering"),
)


class TransitionTest(unittest.TestCase):
    def test_legal_edges(self):
        connection, path = self._database()
        try:
            self.assertEqual(len(LEGAL), 11)
            for index, (src, dst) in enumerate(LEGAL):
                order_id = "legal-%s" % index
                self._insert(connection, order_id, src, "old-stage", "old-note")
                result = transition(order_id, dst, "stage-%s" % dst, "note-%s" % dst, connection)
                row = self._row(connection, order_id)
                self.assertEqual(result["state"], dst)
                self.assertEqual(row["state"], dst)
                self.assertEqual(row["stage"], "stage-%s" % dst)
                self.assertEqual(row["note"], "note-%s" % dst)
                self.assertEqual(
                    connection.execute("SELECT COUNT(*) AS n FROM orders").fetchone()["n"],
                    index + 1,
                )
        finally:
            connection.close()
            os.unlink(path)

    def test_illegal_edges_leave_the_row(self):
        connection, path = self._database()
        try:
            for index, (src, dst) in enumerate(ILLEGAL_EDGES):
                order_id = "illegal-%s" % index
                self._insert(connection, order_id, src, "old-stage", "old-note")
                with self.assertRaises(ValueError) as caught:
                    transition(order_id, dst, "next-stage", "next-note", connection)
                self.assertEqual(str(caught.exception), ILLEGAL)
                row = self._row(connection, order_id)
                self.assertEqual(row["state"], src)
                self.assertEqual(row["stage"], "old-stage")
                self.assertEqual(row["note"], "old-note")
        finally:
            connection.close()
            os.unlink(path)

    def test_b34_default_records_the_superseded_fallback(self):
        self.assertEqual(B34_DEFAULT["question_id"], "B34")
        self.assertIs(B34_DEFAULT["is_default"], True)
        self.assertIn("no exit", B34_DEFAULT["statement"])

    def test_b34_failed_returns_to_building_on_the_same_order(self):
        self.assertEqual(B34["question_id"], "B34")
        self.assertIs(B34["is_default"], False)
        connection, path = self._database()
        try:
            self._insert(connection, "order-f", "failed", "gave-up", "stopped")
            result = transition("order-f", "building", "implement", "try again", connection)
            self.assertEqual(result["state"], "building")
            row = self._row(connection, "order-f")
            self.assertEqual(row["state"], "building")
            self.assertEqual(row["stage"], "implement")
            self.assertEqual(row["note"], "try again")
            self.assertEqual(row["order_id"], "order-f")
            self.assertEqual(
                connection.execute("SELECT COUNT(*) AS n FROM orders").fetchone()["n"],
                1,
            )
        finally:
            connection.close()
            os.unlink(path)

    def test_queued_becomes_discovering_when_discovery_starts(self):
        connection, path = self._database()
        submit_order(_order(), connection)
        connection.close()
        stop = threading.Event()
        claimed = []
        worker = threading.Thread(target=run, args=(path, "worker-a", stop, claimed))
        worker.start()
        try:
            deadline = time.time() + 2
            result = None
            while time.time() < deadline:
                result = self._status(path)
                if result["state"] == "discovering":
                    break
                time.sleep(0.01)
            self.assertEqual(result["state"], "discovering")
            self.assertEqual(result["stage"], "discover")
            self.assertEqual(len(claimed), 1)
            self.assertEqual(claimed[0]["job_type"], "discover")
            reader = connect(path)
            try:
                stored = reader.execute(
                    "SELECT * FROM runs WHERE run_id = 'run-1'"
                ).fetchone()
            finally:
                reader.close()
            self.assertEqual(stored["run_id"], "run-1")
            self.assertEqual(stored["factory_token"], "factory-token-value")
            self.assertEqual(stored["app_token"], "app-token-value")
            self.assertEqual(stored["expires_at"], "2026-12-31T00:00:00Z")
            self.assertEqual(stored["mcp_url"], "https://world.example/mcp")
            self.assertEqual(stored["virtual_now"], "2026-01-01T00:00:00Z")
            self.assertEqual(stored["model_gateway_address"], "https://gateway.example")
            self.assertEqual(stored["model_gateway_key"], "gateway-key-value")
            self.assertIsNone(stored["budget"])
            self.assertIsNone(stored["spent"])
        finally:
            stop.set()
            worker.join(timeout=2)
            os.unlink(path)

    def test_note_writer_strips_tokens(self):
        connection, path = self._database()
        try:
            submit_order(_order(), connection)
            note = "see factory-token-value and app-token-value and gateway-key-value"
            transition("order-1", "discovering", "discover", note, connection)
            row = self._row(connection, "order-1")
            self.assertNotIn("factory-token-value", row["note"])
            self.assertNotIn("app-token-value", row["note"])
            self.assertNotIn("gateway-key-value", row["note"])
            status = order_status({"order_id": "order-1"}, connection)
            encoded = "%s %s" % (status["note"], status["stage"])
            self.assertNotIn("factory-token-value", encoded)
            self.assertNotIn("app-token-value", encoded)
            self.assertNotIn("gateway-key-value", encoded)
            self.assertIn("see", status["note"])
        finally:
            connection.close()
            os.unlink(path)

    def test_unknown_order_is_not_found(self):
        connection, path = self._database()
        try:
            with self.assertRaises(ValueError) as caught:
                transition("missing", "discovering", None, None, connection)
            self.assertEqual(str(caught.exception), NOT_FOUND)
            self.assertEqual(
                connection.execute("SELECT COUNT(*) AS n FROM orders").fetchone()["n"],
                0,
            )
        finally:
            connection.close()
            os.unlink(path)

    def test_allowed_states_are_the_seven_names(self):
        self.assertEqual(
            STATES,
            ("queued", "discovering", "building", "testing", "deploying", "live", "failed"),
        )

    def _insert(self, connection, order_id, state, stage, note):
        connection.execute(
            "INSERT INTO orders (order_id, state, stage, note) VALUES (?, ?, ?, ?)",
            (order_id, state, stage, note),
        )

    def _row(self, connection, order_id):
        return connection.execute(
            "SELECT order_id, state, stage, note FROM orders WHERE order_id = ?",
            (order_id,),
        ).fetchone()

    def _status(self, path):
        reader = connect(path)
        try:
            return order_status({"order_id": "order-1"}, reader)
        finally:
            reader.close()

    def _database(self):
        handle = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
        path = handle.name
        handle.close()
        connection = connect(path)
        apply(connection)
        return connection, path


if __name__ == "__main__":
    unittest.main()
