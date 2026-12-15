import json
import time
import os
import tempfile
import unittest

from harness.front_door.order_status import NOT_FOUND, order_status
from harness.front_door.submit_order import submit_order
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


class OrderStatusTest(unittest.TestCase):
    def test_queued_order_reports_queued_and_null_release(self):
        connection, path = self._database()
        try:
            submit_order(_order(), connection)
            connection.execute(
                "UPDATE orders SET note = ?, release_snapshot = ? WHERE order_id = 'order-1'",
                ("factory-token-value see note", "app-token-value"),
            )
            started = time.time()
            result = order_status({"order_id": "order-1"}, connection)
            self.assertLess(time.time() - started, 5)
            self.assertEqual(result["state"], "queued")
            self.assertIsNone(result["release"])
            self.assertEqual(
                sorted(result.keys()),
                ["note", "release", "stage", "state"],
            )
            encoded = json.dumps(result)
            self.assertNotIn("factory-token-value", encoded)
            self.assertNotIn("app-token-value", encoded)
            self.assertEqual(result["note"], " see note")
        finally:
            connection.close()
            os.unlink(path)

    def test_unknown_order_id_is_a_stable_not_found(self):
        connection, path = self._database()
        try:
            first = self._missing(connection)
            second = self._missing(connection)
            self.assertEqual(first, NOT_FOUND)
            self.assertEqual(second, first)
            self.assertNotIn("failed", first)
            self.assertEqual(
                connection.execute("SELECT COUNT(*) AS n FROM orders").fetchone()["n"],
                0,
            )
        finally:
            connection.close()
            os.unlink(path)

    def test_failed_row_is_returned_unchanged(self):
        connection, path = self._database()
        try:
            connection.execute(
                "INSERT INTO orders (order_id, state) VALUES ('order-f', 'failed')"
            )
            result = order_status({"order_id": "order-f"}, connection)
            self.assertEqual(result["state"], "failed")
            self.assertIsNone(result["release"])
            stored = connection.execute(
                "SELECT state FROM orders WHERE order_id = 'order-f'"
            ).fetchone()
            self.assertEqual(stored["state"], "failed")
        finally:
            connection.close()
            os.unlink(path)

    def test_change_order_keeps_the_product_release(self):
        connection, path = self._database()
        try:
            connection.execute(
                "INSERT INTO products (product_id, client_name, live_version_id) "
                "VALUES ('product-1', 'Example Goods', 'v1')"
            )
            submit_order(
                _order(order_id="change-1", kind="change", product_id="product-1"),
                connection,
            )
            result = order_status({"order_id": "change-1"}, connection)
            self.assertEqual(result["state"], "queued")
            self.assertIsNone(result["release"])
            live = connection.execute(
                "SELECT live_version_id FROM products WHERE product_id = 'product-1'"
            ).fetchone()
            self.assertEqual(live["live_version_id"], "v1")
        finally:
            connection.close()
            os.unlink(path)

    def _missing(self, connection):
        try:
            order_status({"order_id": "missing"}, connection)
        except ValueError as error:
            return str(error)
        self.fail("unknown order id returned a status")

    def _database(self):
        handle = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
        path = handle.name
        handle.close()
        connection = connect(path)
        apply(connection)
        return connection, path


if __name__ == "__main__":
    unittest.main()
