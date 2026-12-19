import inspect
import json
import logging
import os
import tempfile
import unittest

from harness.front_door import submit_order as submit_module
from harness.front_door.submit_order import submit_order, submit_order_tool
from harness.migrate import apply, connect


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
    }
    arguments.update(overrides)
    return arguments


class SubmitOrderTest(unittest.TestCase):
    def test_new_order_is_queued_without_discovery(self):
        connection, path = self._database()
        records = []
        handler = self._capture(records)
        try:
            result = submit_order(_order(), connection)
            self.assertIs(result["accepted"], True)
            self.assertEqual(result["message"], "queued")
            self.assertTrue(result["product_id"])
            encoded = json.dumps(result)
            self.assertNotIn("factory-token-value", encoded)
            self.assertNotIn("app-token-value", encoded)
            self.assertNotIn("ask_person", inspect.getsource(submit_module))
            row = connection.execute(
                "SELECT state FROM orders WHERE order_id = 'order-1'"
            ).fetchone()
            self.assertEqual(row["state"], "queued")
            job = connection.execute("SELECT job_type, locked_at FROM jobs").fetchone()
            self.assertEqual(job["job_type"], "discover")
            self.assertIsNone(job["locked_at"])
            stored = connection.execute("SELECT factory_token, expires_at FROM runs").fetchone()
            self.assertEqual(stored["factory_token"], "factory-token-value")
            self.assertEqual(stored["expires_at"], "2026-12-31T00:00:00Z")
            logged = "\n".join(records)
            self.assertIn("2026-12-31T00:00:00Z", logged)
            self.assertNotIn("factory-token-value", logged)
            self.assertNotIn("app-token-value", logged)
        finally:
            logging.getLogger("harness.event").removeHandler(handler)
            connection.close()
            os.unlink(path)

    def test_duplicate_order_id_keeps_one_row_and_one_job(self):
        connection, path = self._database()
        try:
            first = submit_order(_order(), connection)
            second = submit_order(_order(), connection)
            self.assertEqual(second, first)
            self.assertEqual(
                connection.execute("SELECT COUNT(*) AS n FROM orders").fetchone()["n"],
                1,
            )
            self.assertEqual(
                connection.execute("SELECT COUNT(*) AS n FROM jobs").fetchone()["n"],
                1,
            )
        finally:
            connection.close()
            os.unlink(path)

    def test_the_same_order_id_in_a_new_run_is_a_new_order(self):
        """Every Halden Trail run sends halden-order-1: a new run must build again."""
        from harness.front_door.order_status import order_status
        from harness.front_door.submit_order import world_order_id

        connection, path = self._database()
        try:
            first = submit_order(_order(order_id="halden-order-1", run_id="run-a"), connection)
            connection.execute("UPDATE orders SET state = 'live' WHERE order_id = 'halden-order-1'")
            second = submit_order(_order(order_id="halden-order-1", run_id="run-b"), connection)
            again = submit_order(_order(order_id="halden-order-1", run_id="run-b"), connection)
            self.assertNotEqual(second["product_id"], first["product_id"])
            self.assertEqual(again, second)
            rows = connection.execute(
                "SELECT order_id, run_id, world_order_id, state FROM orders ORDER BY rowid"
            ).fetchall()
            self.assertEqual([row["run_id"] for row in rows], ["run-a", "run-b"])
            self.assertEqual({row["world_order_id"] for row in rows}, {"halden-order-1"})
            key = rows[1]["order_id"]
            self.assertEqual(key, "halden-order-1@run-b")
            self.assertEqual(world_order_id(connection, key), "halden-order-1")
            jobs = connection.execute("SELECT order_id, job_type FROM jobs ORDER BY id").fetchall()
            self.assertEqual([(job["order_id"], job["job_type"]) for job in jobs],
                             [("halden-order-1", "discover"), (key, "discover")])
            stored = connection.execute("SELECT COUNT(*) AS n FROM runs").fetchone()["n"]
            self.assertEqual(stored, 2)
            self.assertEqual(order_status({"order_id": "halden-order-1"}, connection)["state"], "queued")
        finally:
            connection.close()
            os.unlink(path)

    def test_refused_order_is_an_object(self):
        result = submit_order_tool({})
        self.assertIs(result["accepted"], False)
        self.assertIn("order_id", result["message"])
        self.assertNotIn("product_id", result)

    def test_world_json_string_is_stored(self):
        connection, path = self._database()
        try:
            arguments = _order()
            arguments["world"] = json.dumps(arguments["world"])
            result = submit_order(arguments, connection)
            self.assertIs(result["accepted"], True)
            stored = connection.execute("SELECT mcp_url FROM runs").fetchone()
            self.assertEqual(stored["mcp_url"], "https://world.example/mcp")
        finally:
            connection.close()
            os.unlink(path)

    def test_change_without_product_id_creates_nothing(self):
        connection, path = self._database()
        try:
            with self.assertRaises(ValueError) as caught:
                submit_order(_order(kind="change"), connection)
            self.assertIn("product_id", str(caught.exception))
            self.assertEqual(
                connection.execute("SELECT COUNT(*) AS n FROM orders").fetchone()["n"],
                0,
            )
            self.assertEqual(
                connection.execute("SELECT COUNT(*) AS n FROM jobs").fetchone()["n"],
                0,
            )
        finally:
            connection.close()
            os.unlink(path)

    def _database(self):
        handle = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
        path = handle.name
        handle.close()
        connection = connect(path)
        apply(connection)
        return connection, path

    def _capture(self, records):
        class Grab(logging.Handler):
            def emit(self, record):
                records.append(record.getMessage())

        handler = Grab()
        logger = logging.getLogger("harness.event")
        logger.setLevel(logging.INFO)
        logger.addHandler(handler)
        return handler


if __name__ == "__main__":
    unittest.main()
