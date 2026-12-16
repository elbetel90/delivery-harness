"""Host guard, budget, kill switch, token expiry, secret file, and access review."""

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from decimal import Decimal
from pathlib import Path

from harness.change.kill import set_killed
from harness.front_door.deliver import deliver
from harness.front_door.queue import enqueue
from harness.guiderails.access import main as audit_main
from harness.guiderails.budget import STOPPED, UNSET
from harness.guiderails.expiry import practice_refund
from harness.guiderails.kill_cmd import apply_kill, main as kill_main, route_off
from harness.guiderails.secret_cmd import main as secret_main
from harness.ledger import append
from harness.migrate import apply, connect
from harness.releases import add_release
from harness.runtime.flip import flip
from harness.runtime.health import check
from harness.runtime.proxy import ReleaseProxy
from harness.runtime.supervisor import Supervisor
from harness.stages.plugin import fresh_session
from harness.stages.sequence import run_build
from harness.tests.test_runtime import STUB
from harness.worker.run import run
from harness.world.client import WorldClient, WorldError

PLUGIN = Path.home() / "projs/10-academy/routed-harness/policy"
ROOT = Path(__file__).resolve().parents[2]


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


class HostGuardTest(unittest.TestCase):
    def test_payments_on_another_host_does_not_open_a_socket(self):
        called = []

        def transport(url, token, tool, args):
            called.append({"url": url, "tool": tool})
            return {"ok": True}

        client = WorldClient(
            "https://world.example/mcp",
            "factory-token-value",
            "app-token-value",
            transport,
        )
        with self.assertRaises(WorldError):
            client.call_at(
                "https://example-payments.invalid/refund",
                "payments_refund",
                {"line": "L1"},
                "app",
            )
        self.assertEqual(called, [])
        client.call_at(
            "https://gateway.example/v1",
            "complete",
            {},
            "factory",
            gateway_url="https://gateway.example/v1",
        )
        self.assertEqual(called[0]["url"], "https://gateway.example/v1")


class BudgetTest(unittest.TestCase):
    def test_spent_equal_to_the_budget_does_not_start_the_stage(self):
        connection, path = _database()
        calls = []

        def adapter(context):
            calls.append(context["stage"])
            return _ok(context["stage"])

        try:
            _building(connection)
            append(
                "product-1",
                "analyse",
                "shell",
                "local",
                1,
                Decimal("5.00"),
                "1ms",
                "0",
                "c-analyse",
                connection,
            )
            connection.commit()
            result = run_build(
                connection,
                "order-1",
                adapter,
                model=True,
                estimate=Decimal("0.01"),
                environ={"RUN_BUDGET": "5.00"},
            )
            self.assertEqual(result["state"], "failed")
            self.assertEqual(calls, [])
            note = connection.execute(
                "SELECT note FROM orders WHERE order_id = 'order-1'"
            ).fetchone()["note"]
            self.assertEqual(note, STOPPED)
        finally:
            connection.close()
            os.unlink(path)

    def test_an_unset_budget_fails_the_model_call_closed(self):
        connection, path = _database()

        def adapter(context):
            raise AssertionError(context["stage"])

        try:
            _building(connection)
            result = run_build(
                connection,
                "order-1",
                adapter,
                model=True,
                estimate=Decimal("0.01"),
                environ={},
            )
            self.assertEqual(result["state"], "failed")
            note = connection.execute(
                "SELECT note FROM orders WHERE order_id = 'order-1'"
            ).fetchone()["note"]
            self.assertEqual(note, UNSET)
        finally:
            connection.close()
            os.unlink(path)

    def test_a_gateway_remaining_of_zero_stops_the_stage(self):
        connection, path = _database()

        def adapter(context):
            raise AssertionError(context["stage"])

        try:
            _building(connection)
            connection.execute(
                "UPDATE runs SET model_gateway_address = ? WHERE run_id = 'run-1'",
                ("https://gateway.example/v1",),
            )
            connection.commit()
            result = run_build(
                connection,
                "order-1",
                adapter,
                model=True,
                estimate=Decimal("0.01"),
                environ={"RUN_BUDGET": "10"},
                gateway_remaining="0",
            )
            self.assertEqual(result["state"], "failed")
            note = connection.execute(
                "SELECT note FROM orders WHERE order_id = 'order-1'"
            ).fetchone()["note"]
            self.assertEqual(note, STOPPED)
        finally:
            connection.close()
            os.unlink(path)

    def test_a_delivery_still_runs_when_the_budget_is_zero(self):
        connection, path = _database()
        calls = []
        previous = os.environ.get("RUN_BUDGET")
        os.environ["RUN_BUDGET"] = "0"

        def downstream(arguments):
            calls.append(arguments["request_id"])
            return {
                "request_id": arguments["request_id"],
                "status": "handled",
                "summary": "decline",
                "served_by_version": "blue",
            }

        try:
            result = deliver(
                {
                    "product_id": "product-1",
                    "request_id": "req-1",
                    "kind": "ticket.created",
                    "virtual_now": "2026-12-14T00:00:00Z",
                    "payload": {"ticket_id": "t-1"},
                },
                connection,
                downstream,
            )
            self.assertEqual(result["status"], "handled")
            self.assertEqual(calls, ["req-1"])
        finally:
            if previous is None:
                os.environ.pop("RUN_BUDGET", None)
            else:
                os.environ["RUN_BUDGET"] = previous
            connection.close()
            os.unlink(path)


class KillSwitchTest(unittest.TestCase):
    def test_a_killed_stage_job_does_not_call_the_harness(self):
        connection, path = _database()
        calls = []

        def runner(job):
            calls.append(job["job_type"])

        try:
            _building(connection)
            set_killed(connection, "run-1")
            enqueue(connection, "order-1", "build")
            connection.close()
            stop = threading.Event()
            claimed = []
            worker = threading.Thread(
                target=run,
                args=(path, "worker-a", stop, claimed, 0.01, runner),
            )
            worker.start()
            deadline = time.time() + 2
            while time.time() < deadline and not claimed:
                time.sleep(0.01)
            stop.set()
            worker.join(2)
            self.assertFalse(worker.is_alive())
            self.assertEqual(len(claimed), 1)
            self.assertEqual(claimed[0]["job_type"], "build")
            self.assertEqual(calls, [])
        finally:
            if os.path.exists(path):
                os.unlink(path)

    def test_command_output_says_money_is_not_rolled_back(self):
        connection, path = _database()
        previous = os.environ.get("HARNESS_DATABASE_URL")
        os.environ["HARNESS_DATABASE_URL"] = path
        try:
            _building(connection)
            connection.close()
            status = kill_main(["run-1"])
            self.assertEqual(status, 0)
            check_connection = connect(path)
            apply(check_connection)
            flag = check_connection.execute(
                "SELECT kill_flag FROM runs WHERE run_id = 'run-1'"
            ).fetchone()["kill_flag"]
            check_connection.close()
            self.assertEqual(int(flag), 1)
            completed = subprocess.run(
                [sys.executable, "-m", "harness", "kill", "run-1"],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 0)
            self.assertIn("does not roll back world money", completed.stdout)
            self.assertIn("in-flight delivery is left to finish", completed.stdout)
            self.assertNotIn("factory-token-value", completed.stdout)
        finally:
            if previous is None:
                os.environ.pop("HARNESS_DATABASE_URL", None)
            else:
                os.environ["HARNESS_DATABASE_URL"] = previous
            if os.path.exists(path):
                os.unlink(path)

    def test_an_in_flight_delivery_is_not_killed(self):
        root = tempfile.mkdtemp()
        script = os.path.join(root, "stub.py")
        with open(script, "w") as handle:
            handle.write(STUB)
        handle_fd, database = tempfile.mkstemp(suffix=".sqlite3")
        os.close(handle_fd)
        supervisor = Supervisor()
        proxy = ReleaseProxy(supervisor)
        connection = connect(database)
        connection.execute("PRAGMA busy_timeout = 5000")
        apply(connection)
        box = {}

        def deliver_once():
            local = connect(database)
            local.execute("PRAGMA busy_timeout = 5000")
            try:
                box["body"] = proxy.deliver(
                    {
                        "product_id": "product-1",
                        "request_id": "req-live",
                        "kind": "ticket.created",
                        "virtual_now": "2026-12-14T00:00:00Z",
                        "payload": {"ticket_id": "t-1"},
                    },
                    local,
                )
            finally:
                local.close()

        try:
            connection.execute(
                "INSERT INTO runs (run_id, factory_token, app_token) "
                "VALUES ('run-1', 'factory-token-value', 'app-token-value')"
            )
            connection.execute(
                "INSERT INTO products (product_id, client_name) "
                "VALUES ('product-1', 'Example Goods')"
            )
            add_release(
                "product-1",
                "blue",
                "https://git.example/app",
                "sha-blue",
                connection=connection,
            )
            connection.commit()
            seen = os.path.join(root, "seen-blue")
            started = supervisor.start(
                connection,
                "product-1",
                "blue",
                [sys.executable, script],
                extra_env={
                    "HARNESS_STUB_MODE": "pass",
                    "HARNESS_STUB_SLEEP": "0.4",
                    "HARNESS_STUB_SEEN": seen,
                },
            )
            self.assertTrue(check(connection, "product-1", "blue", started["port"]))
            flip(connection, "product-1", "blue")
            thread = threading.Thread(target=deliver_once)
            thread.start()
            deadline = time.time() + 2
            while time.time() < deadline:
                if os.path.exists(seen):
                    with open(seen) as handle:
                        started_line = handle.read()
                    if "req-live" in started_line:
                        break
                time.sleep(0.02)
            else:
                self.fail("deliver did not start")
            lines = apply_kill(connection, "run-1")
            self.assertIn("does not roll back world money", " ".join(lines))
            thread.join(2)
            self.assertFalse(thread.is_alive())
            self.assertEqual(box["body"]["status"], "handled")
            self.assertEqual(box["body"]["served_by_version"], "blue")
            self.assertTrue(supervisor.running("product-1", "blue"))
        finally:
            supervisor.shutdown()
            connection.close()
            os.unlink(database)
            shutil.rmtree(root, ignore_errors=True)

    def test_route_off_pins_tier_1(self):
        if not (PLUGIN / "evaluate.mjs").is_file():
            self.skipTest("pinned plugin is not on this machine")
        session = fresh_session("tier_3", "turn_start")
        decision = route_off(PLUGIN, session)
        self.assertEqual(decision["rule"], "off")
        self.assertEqual(decision["tier"], "tier_1")
        self.assertEqual(decision["effort"], "default")


class ExpiryTest(unittest.TestCase):
    def test_a_past_token_does_not_refund_the_practice_copy(self):
        connection, path = _database()
        calls = []

        def transport(url, token, tool, args):
            calls.append(tool)
            return {"ok": True}

        client = WorldClient(
            "https://world.example/mcp",
            "factory-token-value",
            "app-token-value",
            transport,
        )
        try:
            _open_order(connection, "building", "2026-12-01T00:00:00Z", "2026-12-14T00:00:00Z")
            result = practice_refund(
                client,
                connection,
                "order-1",
                {"line": "L1", "amount": "1.00"},
                "2026-12-20T00:00:00Z",
            )
            self.assertFalse(result["called"])
            self.assertEqual(calls, [])
            row = connection.execute(
                "SELECT state, note FROM orders WHERE order_id = 'order-1'"
            ).fetchone()
            self.assertEqual(row["state"], "failed")
            self.assertEqual(row["note"], "token expired")
        finally:
            connection.close()
            os.unlink(path)

    def test_a_build_compares_the_wall_clock_and_not_virtual_now(self):
        connection, path = _database()
        calls = []

        def transport(url, token, tool, args):
            calls.append(tool)
            return {"ok": True}

        client = WorldClient(
            "https://world.example/mcp",
            "factory-token-value",
            "app-token-value",
            transport,
        )
        try:
            _open_order(connection, "building", "2026-12-31T00:00:00Z", "2027-01-02T00:00:00Z")
            result = practice_refund(
                client,
                connection,
                "order-1",
                {"line": "L1"},
                "2026-12-14T00:00:00Z",
            )
            self.assertTrue(result["called"])
            self.assertEqual(calls, ["payments_refund"])
            self.assertNotIn("mark_build_complete", calls)
        finally:
            connection.close()
            os.unlink(path)


class SecretFileTest(unittest.TestCase):
    def test_stdin_is_written_mode_0600_and_not_echoed(self):
        root = tempfile.mkdtemp()
        path = os.path.join(root, "registration")
        secret = "shown-once-secret"
        previous = os.environ.get("HARNESS_REGISTRATION_SECRET_PATH")
        os.environ["HARNESS_REGISTRATION_SECRET_PATH"] = path
        try:
            completed = subprocess.run(
                [sys.executable, "-m", "harness", "secret", "set"],
                cwd=str(ROOT),
                input=secret + "\n",
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertNotIn(secret, completed.stdout)
            self.assertNotIn(secret, completed.stderr)
            self.assertIn("registering again", completed.stdout)
            mode = stat.S_IMODE(os.stat(path).st_mode)
            self.assertEqual(mode, 0o600)
            with open(path) as handle:
                self.assertEqual(handle.read(), secret)
        finally:
            if previous is None:
                os.environ.pop("HARNESS_REGISTRATION_SECRET_PATH", None)
            else:
                os.environ["HARNESS_REGISTRATION_SECRET_PATH"] = previous
            shutil.rmtree(root, ignore_errors=True)


class AccessReviewTest(unittest.TestCase):
    def test_a_factory_token_on_the_app_exits_1(self):
        root = tempfile.mkdtemp()
        fixture = os.path.join(root, "access.json")
        with open(fixture, "w") as handle:
            json.dump(
                {
                    "app_env": {"FACTORY_TOKEN": "factory-token-value", "APP_TOKEN": "app-tok"},
                    "builder_env": {"PATH": "/usr/bin"},
                    "remotes": ["origin https://git.example/app.git"],
                },
                handle,
            )
        try:
            completed = subprocess.run(
                [sys.executable, "-m", "harness", "audit-access", fixture],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 1)
            self.assertIn("FACTORY_TOKEN", completed.stdout)
            self.assertNotIn("factory-token-value", completed.stdout)
            self.assertIn("app:", completed.stdout)
            self.assertIn("builder:", completed.stdout)
            self.assertIn("remotes:", completed.stdout)
            self.assertEqual(audit_main([fixture]), 1)
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_a_holdout_remote_on_the_builder_exits_1(self):
        root = tempfile.mkdtemp()
        fixture = os.path.join(root, "access.json")
        with open(fixture, "w") as handle:
            json.dump(
                {
                    "app_env": {"APP_TOKEN": "app-tok"},
                    "builder_env": {"PATH": "/usr/bin"},
                    "remotes": ["holdout https://git.example/holdout.git"],
                },
                handle,
            )
        try:
            self.assertEqual(audit_main([fixture]), 1)
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_a_clean_fixture_exits_0(self):
        root = tempfile.mkdtemp()
        fixture = os.path.join(root, "access.json")
        with open(fixture, "w") as handle:
            json.dump(
                {
                    "app_env": {"APP_TOKEN": "app-tok"},
                    "builder_env": {"PATH": "/usr/bin"},
                    "remotes": ["origin https://git.example/app.git"],
                },
                handle,
            )
        try:
            self.assertEqual(audit_main([fixture]), 0)
        finally:
            shutil.rmtree(root, ignore_errors=True)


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


def _open_order(connection, state, expires_at, virtual_now):
    connection.execute(
        "INSERT INTO runs (run_id, factory_token, app_token, expires_at, virtual_now) "
        "VALUES ('run-1', 'factory-token-value', 'app-token-value', ?, ?)",
        (expires_at, virtual_now),
    )
    connection.execute(
        "INSERT INTO products (product_id, client_name) VALUES ('product-1', 'Example Goods')"
    )
    connection.execute(
        "INSERT INTO orders (order_id, run_id, product_id, state) "
        "VALUES ('order-1', 'run-1', 'product-1', ?)",
        (state,),
    )
    connection.commit()
