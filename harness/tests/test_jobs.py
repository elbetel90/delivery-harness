"""The worker's job handlers: change writes the next mold, failures land on the order."""

import json
import os
import tempfile
import unittest

from harness.front_door.submit_order import submit_order
from harness.migrate import apply, connect
from harness.mold import store
from harness.gate.results import record
from harness.worker import jobs as jobs_module
from harness.worker.jobs import Jobs, release_version


def _order(order_id, kind, text, product_id=None):
    arguments = {
        "order_id": order_id,
        "run_id": "run-1",
        "kind": kind,
        "client_name": "Example Goods",
        "request_text": text,
        "world": {
            "mcp_url": "https://world.example/mcp",
            "factory_token": "factory-token-value",
            "app_token": "app-token-value",
            "expires_at": "2026-12-31T00:00:00Z",
        },
        "virtual_now": "2026-12-14T00:00:00Z",
    }
    if product_id:
        arguments["product_id"] = product_id
    return arguments


class _NoSupervisor(object):
    def shutdown(self):
        pass


class JobsTest(unittest.TestCase):
    def setUp(self):
        handle, self.database = tempfile.mkstemp(suffix=".sqlite3")
        os.close(handle)
        self.addCleanup(os.unlink, self.database)
        self.connection = connect(self.database)
        apply(self.connection)
        self.addCleanup(self.connection.close)
        self.jobs = Jobs(self.database, environ={}, supervisor=_NoSupervisor(), transport=self._refuse)

    def _refuse(self, url, token, tool, arguments):
        raise AssertionError("no world call expected")

    def _state(self, order_id):
        return self.connection.execute(
            "SELECT state, note FROM orders WHERE order_id = ?", (order_id,)
        ).fetchone()

    def _product_with_mold(self):
        accepted = submit_order(_order("order-1", "new_product", "Returns desk."), self.connection)
        product_id = accepted["product_id"]
        store(
            product_id,
            "1",
            "rules",
            "services",
            "success",
            [{"statement": "Final sale items are not returned.", "reason": "a person said so",
              "is_default": False, "question_id": "R4"}],
            [{"persona": "ivy", "question": "Final sale?", "answer": "Final sale items are not returned."}],
            self.connection,
        )
        self.connection.execute(
            "UPDATE products SET current_mold_version = '1' WHERE product_id = ?", (product_id,)
        )
        self.connection.commit()
        return product_id

    def test_an_unknown_job_type_does_nothing(self):
        self.assertIsNone(self.jobs.handle({"job_type": "paint", "order_id": "order-1"}))

    def test_a_change_writes_the_next_mold_and_queues_a_build(self):
        product_id = self._product_with_mold()
        submit_order(_order("order-change", "change", "Holiday window: 45 days.", product_id), self.connection)
        result = self.jobs.handle({"job_type": "change", "order_id": "order-change"})
        self.assertEqual(result, {"state": "building", "mold_version": "2"})
        self.assertEqual(self._state("order-change")["state"], "building")
        jobs = self.connection.execute(
            "SELECT job_type FROM jobs WHERE order_id = 'order-change' ORDER BY rowid"
        ).fetchall()
        self.assertEqual([row["job_type"] for row in jobs], ["change", "build"])

    def test_a_failing_job_moves_the_order_to_failed_with_a_note(self):
        accepted = submit_order(_order("order-1", "new_product", "Returns desk."), self.connection)
        submit_order(_order("order-change", "change", "Something new.", accepted["product_id"]), self.connection)
        result = self.jobs.handle({"job_type": "change", "order_id": "order-change"})
        self.assertEqual(result["state"], "failed")
        row = self._state("order-change")
        self.assertEqual(row["state"], "failed")
        self.assertIn("change failed: ValueError", row["note"])


    def test_a_rebuild_takes_the_next_patch_version(self):
        product_id = self._product_with_mold()
        self.assertEqual(release_version(self.connection, "order-1"), "1.0.0")
        record(self.connection, "order-1", False, ["E4:R3"], 1)
        self.assertEqual(release_version(self.connection, "order-1"), "1.0.1")
        self.assertEqual(release_version(self.connection, "order-1", gated=True), "1.0.0")
        record(self.connection, "order-1", True, [], 1)
        self.assertEqual(release_version(self.connection, "order-1", gated=True), "1.0.1")
        submit_order(_order("order-change", "change", "Holiday window.", product_id), self.connection)
        self.assertEqual(release_version(self.connection, "order-change"), "1.1.0")

    def test_a_failed_gate_rebuilds_once_then_stops(self):
        self._product_with_mold()
        self.connection.execute("UPDATE orders SET state = 'building' WHERE order_id = 'order-1'")
        self.connection.commit()
        calls = []

        def fake_build(connection, order_id, host, work_root, environ=None):
            calls.append(order_id)
            connection.execute("UPDATE orders SET state = 'testing' WHERE order_id = ?", (order_id,))
            connection.execute(
                "UPDATE products SET repo_url = 'file:///repo.git' WHERE product_id = "
                "(SELECT product_id FROM orders WHERE order_id = ?)", (order_id,)
            )
            return {"state": "testing", "checkout": self.database + ".checkout", "commit": "a" * 40}

        def fake_gate(connection, order_id, checkout, command, version, environ=None):
            record(connection, order_id, False, ["E4:R3"], 1)
            connection.execute("UPDATE orders SET state = 'failed' WHERE order_id = ?", (order_id,))
            connection.commit()
            return {"state": "failed", "enqueued": False}

        originals = (jobs_module.build_product, jobs_module.run_gate)
        jobs_module.build_product, jobs_module.run_gate = fake_build, fake_gate
        self.addCleanup(setattr, jobs_module, "build_product", originals[0])
        self.addCleanup(setattr, jobs_module, "run_gate", originals[1])
        self.jobs._host = object()
        first = self.jobs.handle({"job_type": "build", "order_id": "order-1"})
        self.assertEqual(first, {"state": "building", "rebuild": True})
        self.assertIn("E4:R3", self._state("order-1")["note"])
        second = self.jobs.handle({"job_type": "build", "order_id": "order-1"})
        self.assertEqual(second["state"], "failed")
        self.assertEqual(self._state("order-1")["state"], "failed")
        versions = [row["version"] for row in self.connection.execute(
            "SELECT version FROM releases ORDER BY id")]
        self.assertEqual(versions, ["1.0.0", "1.0.1"])


    def _run_row(self):
        return {"mcp_url": "https://world.example/mcp/runs/r1", "factory_token": "factory-token-value"}

    def test_the_worlds_tools_list_becomes_the_mold_services(self):
        seen = []

        def lister(url, token):
            seen.append((url, token))
            return [{
                "name": "payments_refund_line",
                "description": "Refund part or all of one order line",
                "inputSchema": {
                    "type": "object",
                    "properties": {"amount": {}, "reason": {}, "line_id": {}, "order_id": {}, "idempotency_key": {}},
                    "required": ["amount", "reason", "line_id", "order_id", "idempotency_key"],
                },
            }]

        jobs = Jobs(self.database, environ={}, supervisor=_NoSupervisor(), transport=self._refuse, lister=lister)
        services = json.loads(jobs.world_tools(self._run_row()))
        self.assertEqual(seen, [("https://world.example/mcp/runs/r1", "factory-token-value")])
        tool = services["tools"][0]
        self.assertEqual(tool["name"], "payments_refund_line")
        self.assertIn("order_id", tool["required"])
        self.assertNotIn("factory-token-value", json.dumps(services))

    def test_the_full_tools_list_is_kept_in_a_file_without_the_token(self):
        listed = [{"name": "payments_get", "description": "Read one payment",
                   "inputSchema": {"type": "object", "properties": {"payment_id": {"type": "string"}},
                                   "required": ["payment_id"]}}]
        folder = tempfile.mkdtemp()
        jobs = Jobs(self.database, environ={"HARNESS_TOOLS_DIR": folder}, supervisor=_NoSupervisor(),
                    transport=self._refuse, lister=lambda url, token: listed)
        jobs.world_tools(self._run_row(), "Larkspur Pantry", "run-42")
        path = os.path.join(folder, "larkspur-pantry-run-42.json")
        text = open(path).read()
        saved = json.loads(text)
        self.assertEqual(saved["tools"], listed)
        self.assertEqual((saved["count"], saved["run_id"]), (1, "run-42"))
        self.assertNotIn("factory-token-value", text)

    def test_an_unreadable_tools_list_leaves_discovery_to_go_on(self):
        def lister(url, token):
            raise OSError("down")

        jobs = Jobs(self.database, environ={}, supervisor=_NoSupervisor(), transport=self._refuse, lister=lister)
        self.assertIsNone(jobs.world_tools(self._run_row()))
        self.assertIsNone(jobs.world_tools({"mcp_url": "synthetic://check", "factory_token": "t"}))


if __name__ == "__main__":
    unittest.main()
