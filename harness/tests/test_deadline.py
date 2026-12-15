import os
import tempfile
import time
import unittest

from harness.front_door.deliver import budget_seconds, deliver
from harness.migrate import apply, connect


def _delivery():
    return {
        "product_id": "product-slow",
        "request_id": "request-slow",
        "kind": "ticket.created",
        "virtual_now": "2026-01-01T00:00:00Z",
        "payload": {"text": "hello"},
    }


class DeadlineTest(unittest.TestCase):
    def test_halden_run_is_120_and_any_other_run_is_60(self):
        connection, path = self._database()
        try:
            self._run(connection, "run-h", "product-h", scenario="Halden Trail")
            self._run(connection, "run-c", "product-c", client="Halden Trail")
            self._run(connection, "run-o", "product-o", scenario="Other Desk")
            self.assertEqual(budget_seconds(connection, "product-h"), 120)
            self.assertEqual(budget_seconds(connection, "product-c"), 120)
            self.assertEqual(budget_seconds(connection, "product-o"), 60)
            self.assertEqual(budget_seconds(connection, "product-missing"), 60)
        finally:
            connection.close()
            os.unlink(path)

    def test_slow_handler_is_rejected_once_inside_the_deadline(self):
        connection, path = self._database()
        calls = []

        def slow(_arguments):
            calls.append(1)
            time.sleep(3)
            return {"status": "handled", "summary": "late", "served_by_version": "v9"}

        try:
            self._run(connection, "run-1", "product-slow", deadline="0.25")
            started = time.time()
            first = deliver(_delivery(), connection, slow)
            elapsed = time.time() - started
            self.assertEqual(first["status"], "rejected")
            self.assertEqual(first["summary"], "deadline missed")
            self.assertLess(elapsed, 0.25 + 1)
            second = deliver(_delivery(), connection, slow)
            self.assertEqual(second, first)
            self.assertEqual(calls, [1])
        finally:
            connection.close()
            os.unlink(path)

    def _run(self, connection, run_id, product_id, scenario=None, client=None, deadline=None):
        connection.execute(
            "INSERT INTO runs (run_id, scenario_identity, deadline_seconds) VALUES (?, ?, ?)",
            (run_id, scenario, deadline),
        )
        connection.execute(
            "INSERT INTO orders (order_id, run_id, product_id, client_name, state) "
            "VALUES (?, ?, ?, ?, 'queued')",
            (run_id, run_id, product_id, client),
        )
        connection.commit()

    def _database(self):
        handle = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
        path = handle.name
        handle.close()
        connection = connect(path)
        apply(connection)
        return connection, path


if __name__ == "__main__":
    unittest.main()
