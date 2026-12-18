"""A change keeps the live release up until the new one has passed smoke."""

import json
import os
import shutil
import sys
import tempfile
import unittest

from harness.runtime.hold import HELD_SUMMARY
from decimal import Decimal

from harness.change.deploy import finish_change
from harness.change.holiday import encode_holiday, policy_version
from harness.change.kill import set_killed
from harness.front_door.order_status import order_status
from harness.front_door.submit_order import submit_order
from harness.gate.results import record
from harness.migrate import apply, connect
from harness.mold import read, store
from harness.releases import add_release, live_version
from harness.runtime.flip import flip
from harness.runtime.health import check
from harness.runtime.proxy import ReleaseProxy
from harness.runtime.supervisor import Supervisor
from harness.stages.sequence import run_build
from harness.tests.test_runtime import STUB


def _ok(stage):
    return {
        "outcome": "0",
        "tokens": 1,
        "cost": Decimal("0"),
        "time": "1ms",
        "commit": "c-" + stage,
        "harness": "shell",
        "model": "local",
    }


class RecordingSupervisor(Supervisor):
    def __init__(self):
        Supervisor.__init__(self)
        self.envs = []

    def start(
        self,
        connection,
        product_id,
        version,
        command,
        app_token=None,
        image_digest=None,
        extra_env=None,
    ):
        self.envs.append(dict(extra_env or {}))
        return Supervisor.start(
            self,
            connection,
            product_id,
            version,
            command,
            app_token=app_token,
            image_digest=image_digest,
            extra_env=extra_env,
        )


class World(object):
    def __init__(self):
        self.calls = []

    def call(self, tool, payload, token_kind):
        self.calls.append({"tool": tool, "payload": payload, "token": token_kind})
        return {"ok": True}


class ChangeDeployTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.script = os.path.join(self.root, "stub.py")
        with open(self.script, "w") as handle:
            handle.write(STUB)
        handle_fd, self.database = tempfile.mkstemp(suffix=".sqlite3")
        os.close(handle_fd)
        self.addCleanup(os.unlink, self.database)
        self.supervisor = RecordingSupervisor()
        self.addCleanup(self.supervisor.shutdown)
        self.proxy = ReleaseProxy(self.supervisor)
        self._connections = []
        self.addCleanup(self._close)

    def test_change_order_stays_queued_while_blue_still_serves(self):
        connection = self._connect()
        self._releases(connection, "sha-blue", "abcdef1")
        self._boot(connection, "blue")
        self.assertTrue(check(connection, "product-1", "blue", self._port(connection, "blue")))
        flip(connection, "product-1", "blue")
        accepted = submit_order(self._change_order(), connection)
        self.assertTrue(accepted["accepted"])
        self.assertEqual(accepted["product_id"], "product-1")
        status = order_status({"order_id": "order-change"}, connection)
        self.assertEqual(status["state"], "queued")
        self.assertNotIn("release", status)
        self.assertEqual(live_version("product-1", connection), "blue")
        # A ticket opened after the change order waits for the new version.
        held = self.proxy.deliver(self._delivery("req-new-ticket"), connection)
        self.assertEqual(held["status"], "deferred")
        self.assertEqual(held["summary"], HELD_SUMMARY)
        # Everything else (here a world event) is still served by blue meanwhile.
        event = dict(self._delivery("req-live"), kind="webhook")
        body = self.proxy.deliver(event, connection)
        self.assertEqual(body["status"], "handled")
        self.assertEqual(body["served_by_version"], "blue")
        jobs = connection.execute("SELECT job_type FROM jobs").fetchall()
        self.assertEqual([row["job_type"] for row in jobs], ["change"])
        again = submit_order(self._change_order(), connection)
        self.assertEqual(again["product_id"], "product-1")
        count = connection.execute("SELECT COUNT(*) AS n FROM jobs").fetchone()["n"]
        self.assertEqual(count, 1)
        self.assertEqual(live_version("product-1", connection), "blue")
        self.assertFalse(self.supervisor.running("product-1", "green"))

    def test_red_gate_leaves_the_pointer_and_does_not_report(self):
        connection = self._connect()
        self._releases(connection, "sha-blue", "abcdef1")
        self._testing_order(connection, passed=False)
        world = World()
        result = finish_change(
            connection,
            "order-change",
            "green",
            self._command(),
            world,
            self.supervisor,
            proxy=self.proxy,
        )
        self.assertEqual(result["state"], "failed")
        self.assertFalse(result["reported"])
        self.assertIsNone(live_version("product-1", connection))
        self.assertEqual(world.calls, [])
        self.assertEqual(self.supervisor.envs, [])
        note = connection.execute(
            "SELECT note FROM orders WHERE order_id = 'order-change'"
        ).fetchone()["note"]
        self.assertEqual(note, "checks have not passed")

    def test_previous_release_must_be_running_before_green_starts(self):
        connection = self._connect()
        self._releases(connection, "sha-blue", "abcdef1")
        connection.execute(
            "UPDATE releases SET healthy = 1 WHERE product_id = 'product-1' AND version = 'blue'"
        )
        flip(connection, "product-1", "blue")
        self._testing_order(connection, passed=True)
        world = World()
        result = finish_change(
            connection,
            "order-change",
            "green",
            self._command(),
            world,
            self.supervisor,
            proxy=self.proxy,
        )
        self.assertEqual(result["state"], "failed")
        self.assertFalse(result["reported"])
        self.assertEqual(live_version("product-1", connection), "blue")
        self.assertEqual(world.calls, [])
        self.assertEqual(self.supervisor.envs, [])
        note = connection.execute(
            "SELECT note FROM orders WHERE order_id = 'order-change'"
        ).fetchone()["note"]
        self.assertEqual(note, "previous release is not running")

    def test_green_gate_reports_once_and_keeps_blue_up(self):
        connection = self._connect()
        self._releases(connection, "sha-blue", "abcdef1")
        self._holiday_mold(connection)
        self._boot(connection, "blue")
        self.assertTrue(check(connection, "product-1", "blue", self._port(connection, "blue")))
        flip(connection, "product-1", "blue")
        self._testing_order(connection, passed=True)
        world = World()
        result = finish_change(
            connection,
            "order-change",
            "green",
            self._command(),
            world,
            self.supervisor,
            proxy=self.proxy,
            extra_env=self._env("green"),
        )
        self.assertEqual(result["state"], "live")
        self.assertTrue(result["reported"])
        self.assertEqual(result["running_before_flip"], ["blue", "green"])
        self.assertTrue(self.supervisor.running("product-1", "blue"))
        self.assertTrue(self.supervisor.running("product-1", "green"))
        self.assertEqual(live_version("product-1", connection), "green")
        self.assertEqual(self.supervisor.envs[-1]["POLICY_VERSION"], "holiday")
        self.assertEqual(len(world.calls), 1)
        call = world.calls[0]
        self.assertEqual(call["tool"], "report_change_live")
        self.assertEqual(call["token"], "factory")
        self.assertEqual(
            sorted(call["payload"].keys()),
            ["commit_sha", "order_id", "version"],
        )
        self.assertEqual(call["payload"]["order_id"], "order-change")
        self.assertEqual(call["payload"]["version"], "green")
        self.assertEqual(call["payload"]["commit_sha"], "abcdef1")
        again = finish_change(
            connection,
            "order-change",
            "green",
            self._command(),
            world,
            self.supervisor,
            proxy=self.proxy,
            extra_env=self._env("green"),
        )
        self.assertEqual(again["state"], "live")
        self.assertFalse(again["reported"])
        self.assertEqual(len(world.calls), 1)

    def test_failed_smoke_restores_blue_and_does_not_report(self):
        connection = self._connect()
        self._releases(connection, "sha-blue", "abcdef1")
        self._boot(connection, "blue")
        self.assertTrue(check(connection, "product-1", "blue", self._port(connection, "blue")))
        flip(connection, "product-1", "blue")
        self._testing_order(connection, passed=True)
        world = World()
        result = finish_change(
            connection,
            "order-change",
            "green",
            self._command(),
            world,
            self.supervisor,
            proxy=self.proxy,
            extra_env=self._env("green", mode="refund"),
        )
        self.assertEqual(result["state"], "failed")
        self.assertFalse(result["reported"])
        self.assertEqual(world.calls, [])
        self.assertEqual(live_version("product-1", connection), "blue")
        note = connection.execute(
            "SELECT note FROM orders WHERE order_id = 'order-change'"
        ).fetchone()["note"]
        self.assertEqual(note, "smoke failed")
        self.assertTrue(self.supervisor.running("product-1", "blue"))

    def _connect(self):
        connection = connect(self.database)
        connection.execute("PRAGMA busy_timeout = 5000")
        apply(connection)
        self._connections.append(connection)
        return connection

    def _close(self):
        for connection in self._connections:
            connection.close()

    def _command(self):
        return [sys.executable, self.script]

    def _env(self, name, mode="pass"):
        return {
            "HARNESS_STUB_MODE": mode,
            "HARNESS_STUB_SLEEP": "0",
            "HARNESS_STUB_SEEN": os.path.join(self.root, "seen-%s" % name),
        }

    def _releases(self, connection, blue_sha, green_sha):
        connection.execute(
            "INSERT OR IGNORE INTO products (product_id, client_name) "
            "VALUES ('product-1', 'Example Goods')"
        )
        add_release(
            "product-1",
            "blue",
            "https://git.example/app",
            blue_sha,
            connection=connection,
        )
        add_release(
            "product-1",
            "green",
            "https://git.example/app",
            green_sha,
            connection=connection,
        )
        if connection.isolation_level is not None:
            connection.commit()

    def _holiday_mold(self, connection):
        store(
            "product-1",
            "1",
            "version one rules",
            "services",
            "success",
            [
                {
                    "statement": "Final sale items are not returned.",
                    "reason": "a person said so",
                    "is_default": False,
                    "question_id": "R4",
                }
            ],
            [
                {
                    "persona": "sam",
                    "question": "What about final sale?",
                    "answer": "Final sale items are not returned.",
                }
            ],
            connection,
        )
        encode_holiday(
            connection,
            "product-1",
            "1",
            "2",
            "The holiday window is 45 days. Everything else stays the same.",
        )

    def _testing_order(self, connection, passed):
        connection.execute(
            "INSERT INTO orders ("
            "order_id, run_id, kind, product_id, client_name, state"
            ") VALUES ('order-change', 'run-change', 'change', 'product-1', "
            "'Example Goods', 'testing')"
        )
        record(connection, "order-change", passed, [] if passed else ["holdout"], 1)
        if connection.isolation_level is not None:
            connection.commit()

    def _boot(self, connection, version, mode="pass"):
        return self.supervisor.start(
            connection,
            "product-1",
            version,
            self._command(),
            extra_env=self._env(version, mode),
        )

    def _port(self, connection, version):
        return connection.execute(
            "SELECT port FROM releases WHERE product_id = 'product-1' AND version = ?",
            (version,),
        ).fetchone()["port"]

    def _change_order(self):
        return {
            "order_id": "order-change",
            "run_id": "run-change",
            "kind": "change",
            "product_id": "product-1",
            "client_name": "Example Goods",
            "request_text": "Holiday window.",
            "world": {
                "mcp_url": "https://world.example/mcp",
                "factory_token": "factory-token-value",
                "app_token": "app-token-value",
                "expires_at": "2026-12-31T00:00:00Z",
            },
            "virtual_now": "2026-12-14T00:00:00Z",
        }

    def _delivery(self, request_id):
        return {
            "product_id": "product-1",
            "request_id": request_id,
            "kind": "ticket.created",
            "virtual_now": "2026-12-14T00:00:00Z",
            "payload": {"ticket_id": "t-1"},
        }


class KillSwitchTest(unittest.TestCase):
    def test_a_set_flag_skips_the_adapter(self):
        connection, path = _database()
        calls = []

        def adapter(context):
            calls.append(context["stage"])
            return _ok(context["stage"])

        try:
            _building(connection)
            set_killed(connection, "run-1")
            result = run_build(connection, "order-1", adapter)
            self.assertEqual(result, {"state": "failed", "stopped": "analyse"})
            self.assertEqual(calls, [])
            row = connection.execute(
                "SELECT state, note FROM orders WHERE order_id = 'order-1'"
            ).fetchone()
            self.assertEqual(row["state"], "failed")
            self.assertEqual(row["note"], "kill switch")
            count = connection.execute("SELECT COUNT(*) AS n FROM stage_runs").fetchone()["n"]
            self.assertEqual(count, 0)
        finally:
            connection.close()
            os.unlink(path)

    def test_a_flag_set_after_analyse_skips_plan(self):
        connection, path = _database()
        calls = []

        def adapter(context):
            calls.append(context["stage"])
            if context["stage"] == "analyse":
                set_killed(connection, "run-1")
            return _ok(context["stage"])

        try:
            _building(connection)
            result = run_build(connection, "order-1", adapter)
            self.assertEqual(result, {"state": "failed", "stopped": "plan"})
            self.assertEqual(calls, ["analyse"])
            row = connection.execute(
                "SELECT state, note, stage FROM orders WHERE order_id = 'order-1'"
            ).fetchone()
            self.assertEqual(row["state"], "failed")
            self.assertEqual(row["note"], "kill switch")
            self.assertEqual(row["stage"], "plan")
        finally:
            connection.close()
            os.unlink(path)


class HolidayMoldTest(unittest.TestCase):
    def test_holiday_keeps_the_final_sale_rule_and_names_its_version(self):
        connection, path = _database()
        kept = "Final sale items are not returned."
        try:
            connection.execute(
                "INSERT INTO products (product_id, client_name) VALUES ('product-1', 'Example Goods')"
            )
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
                        "question_id": "R4",
                    }
                ],
                [
                    {
                        "persona": "sam",
                        "question": "What about final sale?",
                        "answer": kept,
                    }
                ],
                connection,
            )
            encode_holiday(
                connection,
                "product-1",
                "1",
                "2",
                "The holiday window is 45 days. Everything else stays the same.",
            )
            current = read("product-1", "2", connection)
            previous = read("product-1", "1", connection)
            rules = json.loads(current["rules"])
            self.assertEqual(rules["previous_version"], "1")
            self.assertEqual(rules["policy_version"], "holiday")
            statements = [item["statement"] for item in current["decisions"]]
            self.assertIn(kept, statements)
            self.assertIn(
                "Deliveries from 15 November through 31 December are in the holiday range.",
                statements,
            )
            self.assertIn("The holiday refund window is 45 days.", statements)
            self.assertIn("Late credit is 10% after the label fee.", statements)
            self.assertIn("The approval limit is 150.", statements)
            self.assertIn("All other rules are unchanged.", statements)
            self.assertEqual(
                [item["statement"] for item in previous["decisions"]],
                [kept],
            )
            self.assertEqual(previous["rules"], "version one rules")
            self.assertEqual(policy_version(connection, "product-1"), "holiday")
        finally:
            connection.close()
            os.unlink(path)


def _database():
    handle, path = tempfile.mkstemp(suffix=".sqlite")
    os.close(handle)
    connection = connect(path)
    apply(connection)
    return connection, path


def _building(connection):
    connection.execute(
        "INSERT INTO runs (run_id, factory_token, app_token) VALUES (?, ?, ?)",
        ("run-1", "factory-token-value", "app-token-value"),
    )
    connection.execute(
        "INSERT INTO products (product_id, client_name) VALUES ('product-1', 'Example Goods')"
    )
    connection.execute(
        "INSERT INTO orders (order_id, run_id, product_id, state) "
        "VALUES ('order-1', 'run-1', 'product-1', 'building')"
    )
    connection.execute(
        "UPDATE products SET current_mold_version = '1' WHERE product_id = 'product-1'"
    )
    connection.execute(
        "INSERT INTO mold_versions ("
        "product_id, version, rules, services, success_measures, decisions, answers"
        ") VALUES ('product-1', '1', 'rules', 'services', 'success', '[]', '[]')"
    )
    connection.commit()
