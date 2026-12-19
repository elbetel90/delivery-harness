import json
import logging
import os
import tempfile
import threading
import time
import unittest

from harness.front_door.deliver import deliver, deliver_tool
from harness.migrate import apply, connect


def _delivery(**overrides):
    arguments = {
        "product_id": "product-1",
        "request_id": "request-1",
        "kind": "ticket.created",
        "virtual_now": "2026-01-01T00:00:00Z",
        "payload": {"text": "the tent leaked"},
    }
    arguments.update(overrides)
    return arguments


def _downstream(calls, summary="first result"):
    def fake(arguments):
        calls.append(arguments["request_id"])
        return {
            "status": "handled",
            "summary": summary,
            "served_by_version": "v1",
        }

    return fake


class DeliverStoreTest(unittest.TestCase):
    def test_second_call_returns_the_first_body(self):
        connection, path = self._database()
        calls = []
        records = []
        handler = self._capture(records)
        try:
            first = deliver(_delivery(), connection, _downstream(calls))
            second = deliver(_delivery(), connection, _downstream(calls, "second"))
            self.assertEqual(second, first)
            self.assertEqual(first["status"], "handled")
            self.assertEqual(first["served_by_version"], "v1")
            self.assertEqual(first["summary"], "first result")
            self.assertEqual(calls, ["request-1"])
            stored = connection.execute(
                "SELECT payload FROM deliveries WHERE request_id = 'request-1'"
            ).fetchone()
            self.assertIn("the tent leaked", stored["payload"])
            logged = "\n".join(records)
            self.assertNotIn("the tent leaked", logged)
            self.assertIn("request-1", logged)
        finally:
            logging.getLogger("harness.event").removeHandler(handler)
            connection.close()
            os.unlink(path)

    def test_concurrent_duplicate_calls_downstream_once(self):
        _owner, path = self._database()
        _owner.close()
        calls = []
        started = threading.Event()

        def slow(arguments):
            started.set()
            time.sleep(0.1)
            calls.append(arguments["request_id"])
            return {
                "status": "deferred",
                "summary": "waiting",
                "served_by_version": "v3",
            }

        results = []
        barrier = threading.Barrier(2)

        def worker():
            connection = connect(path)
            try:
                barrier.wait(timeout=2)
                results.append(deliver(_delivery(), connection, slow))
            finally:
                connection.close()

        threads = [threading.Thread(target=worker), threading.Thread(target=worker)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=3)
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0], results[1])
        self.assertEqual(calls, ["request-1"])
        self.assertTrue(started.is_set())
        os.unlink(path)

    def test_refused_delivery_is_rejected_status(self):
        result = deliver_tool({"request_id": "request-1"})
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(result["request_id"], "request-1")
        self.assertIn("product_id", result["summary"])
        self.assertLessEqual(len(result["summary"]), 2000)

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
