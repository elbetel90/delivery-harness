"""Loopback releases, health, the live pointer, and deliver to the pinned version."""

import json
import os
from pathlib import Path
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest

from harness.gate.results import record
from harness.migrate import apply, connect
from harness.releases import add_release, live_version
from harness.runtime.deploy import finish_deploy
from harness.runtime.flip import NOT_HEALTHY, flip
from harness.runtime.health import check
from harness.runtime.proxy import ReleaseProxy, in_flight_count
from harness.runtime.supervisor import BIND, NOT_CONFIGURED, Supervisor

STUB = r"""
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn

_LOCK = threading.Lock()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length) if length else b""
        try:
            incoming = json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            incoming = {}
        self._record(incoming)
        mode = os.environ.get("HARNESS_STUB_MODE") or "pass"
        if self.path == "/health":
            if mode == "bad-health":
                payload = {
                    "pass": False,
                    "action": "refund",
                    "mutating": ["payments_refund"],
                }
            else:
                payload = {"pass": True, "action": "decline", "mutating": []}
        else:
            delay = float(os.environ.get("HARNESS_STUB_SLEEP") or "0")
            if delay:
                time.sleep(delay)
            if mode == "refund":
                payload = {
                    "status": "handled",
                    "summary": "refund",
                    "served_by_version": "stub",
                }
            else:
                payload = {
                    "status": "handled",
                    "summary": "decline",
                    "served_by_version": "stub",
                }
        data = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)

    def _record(self, incoming):
        path = os.environ.get("HARNESS_STUB_SEEN")
        if not path:
            return
        line = json.dumps(
            {
                "path": self.path,
                "request_id": incoming.get("request_id"),
                "keys": sorted(incoming.keys()),
                "authorization": self.headers.get("Authorization"),
                "factory": os.environ.get("FACTORY_TOKEN"),
            }
        )
        with _LOCK:
            with open(path, "a") as handle:
                handle.write(line + "\n")

    def log_message(self, fmt, *args):
        return


class Server(ThreadingMixIn, HTTPServer):
    daemon_threads = True


def main():
    if sys.argv[1:] == ["open"]:
        seen = os.environ.get("HARNESS_STUB_SEEN")
        if seen:
            with open(seen, "w") as handle:
                handle.write(str(os.getpid()))
        print("BIND=0.0.0.0", flush=True)
        print("PORT=9", flush=True)
        time.sleep(30)
        return
    server = Server(("127.0.0.1", 0), Handler)
    print("BIND=127.0.0.1", flush=True)
    print("PORT=%s" % server.server_address[1], flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
"""


class Payments:
    def __init__(self):
        self.calls = []

    def refund(self, *args):
        self.calls.append(args)


class World:
    def __init__(self):
        self.calls = []

    def call(self, tool, payload, token_kind):
        self.calls.append({"tool": tool, "payload": payload, "token": token_kind})
        return {"ok": True}


class Trace(object):
    def __init__(self, connection):
        object.__setattr__(self, "connection", connection)
        object.__setattr__(self, "statements", [])

    def execute(self, sql, parameters=()):
        self.statements.append(" ".join(sql.split()))
        return self.connection.execute(sql, parameters)

    def __setattr__(self, name, value):
        setattr(self.connection, name, value)

    def __getattr__(self, name):
        return getattr(self.connection, name)


class RuntimeTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.script = os.path.join(self.root, "stub.py")
        with open(self.script, "w") as handle:
            handle.write(STUB)
        handle_fd, self.database = tempfile.mkstemp(suffix=".sqlite3")
        os.close(handle_fd)
        self.addCleanup(os.unlink, self.database)
        self.supervisor = Supervisor()
        self.addCleanup(self.supervisor.shutdown)
        self.proxy = ReleaseProxy(self.supervisor)

    def test_started_port_accepts_and_a_second_release_leaves_the_first_up(self):
        connection = self._connect()
        self._release(connection, "product-1", "blue")
        self._release(connection, "product-1", "green")
        connection.commit()
        first = self.supervisor.start(
            connection, "product-1", "blue", self._command(), extra_env=self._env("blue")
        )
        self.assertEqual(first["bind"], BIND)
        socket.create_connection((BIND, first["port"]), 1).close()
        row = self._process_row(connection, "product-1", "blue")
        self.assertEqual(row["pid"], first["pid"])
        self.assertEqual(row["port"], first["port"])
        second = self.supervisor.start(
            connection, "product-1", "green", self._command(), extra_env=self._env("green")
        )
        self.assertNotEqual(second["port"], first["port"])
        socket.create_connection((BIND, first["port"]), 1).close()
        socket.create_connection((BIND, second["port"]), 1).close()
        self.assertTrue(self.supervisor.running("product-1", "blue"))
        self.assertTrue(self.supervisor.running("product-1", "green"))
        connection.close()

    def test_a_release_runs_its_own_package_not_the_harness_checkouts(self):
        """python -m counter from the harness checkout once ran the checkout's counter."""
        release = os.path.join(self.root, "release")
        os.makedirs(os.path.join(release, "counter"))
        open(os.path.join(release, "counter", "__init__.py"), "w").close()
        seen = os.path.join(self.root, "ran")
        with open(os.path.join(release, "counter", "__main__.py"), "w") as handle:
            handle.write("import os\nopen(os.environ['HARNESS_STUB_SEEN'], 'w').write(__file__)\n" + STUB)
        connection = self._connect()
        self._release(connection, "product-1", "blue")
        connection.commit()
        here = os.getcwd()
        os.chdir(str(Path(__file__).resolve().parents[2]))
        try:
            self.supervisor.start(connection, "product-1", "blue", [sys.executable, "-m", "counter"],
                                  extra_env={"PYTHONPATH": release, "HARNESS_STUB_SEEN": seen})
        finally:
            os.chdir(here)
        with open(seen) as handle:
            self.assertTrue(handle.read().startswith(release))
        connection.close()

    def test_open_bind_is_refused(self):
        connection = self._connect()
        self._release(connection, "product-1", "blue")
        connection.commit()
        seen = os.path.join(self.root, "open-pid")
        with self.assertRaises(ValueError):
            self.supervisor.start(
                connection,
                "product-1",
                "blue",
                [sys.executable, self.script, "open"],
                extra_env={"HARNESS_STUB_SEEN": seen},
            )
        row = self._process_row(connection, "product-1", "blue")
        self.assertIsNone(row["pid"])
        self.assertIsNone(row["port"])
        with open(seen) as handle:
            pid = int(handle.read())
        self._wait_until(lambda: not _alive(pid), 3)
        connection.close()

    def test_image_without_a_command_is_not_a_container(self):
        connection = self._connect()
        self._release(connection, "product-1", "blue", image_digest="sha256:abc")
        connection.commit()
        with self.assertRaises(ValueError) as raised:
            self.supervisor.start(
                connection,
                "product-1",
                "blue",
                None,
                image_digest="sha256:abc",
            )
        self.assertEqual(str(raised.exception), NOT_CONFIGURED)
        connection.close()

    def test_failing_fixture_stays_unhealthy_and_blocks_the_pointer(self):
        connection = self._connect()
        self._release(connection, "product-1", "blue")
        connection.commit()
        payments = Payments()
        started = self.supervisor.start(
            connection,
            "product-1",
            "blue",
            self._command(),
            extra_env=self._env("blue", mode="bad-health"),
        )
        self.assertFalse(
            check(connection, "product-1", "blue", started["port"], payments=payments)
        )
        self.assertEqual(payments.calls, [])
        self.assertFalse(self._healthy(connection, "product-1", "blue"))
        self.assertIsNone(live_version("product-1", connection))
        with self.assertRaises(ValueError) as raised:
            flip(connection, "product-1", "blue")
        self.assertEqual(str(raised.exception), NOT_HEALTHY)
        self.assertIsNone(live_version("product-1", connection))
        connection.close()

    def test_passing_fixture_marks_healthy_without_calling_payments(self):
        connection = self._connect()
        self._release(connection, "product-1", "blue")
        connection.commit()
        payments = Payments()
        started = self._boot(connection, "product-1", "blue")
        self.assertTrue(
            check(connection, "product-1", "blue", started["port"], payments=payments)
        )
        self.assertEqual(payments.calls, [])
        self.assertTrue(self._healthy(connection, "product-1", "blue"))
        self.assertIsNone(live_version("product-1", connection))
        connection.close()

    def test_flip_sends_new_deliveries_to_green_and_leaves_blue_running(self):
        connection = self._connect()
        self._release(connection, "product-1", "blue")
        self._release(connection, "product-1", "green")
        connection.commit()
        self._boot(connection, "product-1", "blue")
        self._boot(connection, "product-1", "green")
        check_port = self._process_row(connection, "product-1", "blue")["port"]
        self.assertTrue(check(connection, "product-1", "blue", check_port, payments=Payments()))
        green_port = self._process_row(connection, "product-1", "green")["port"]
        self.assertTrue(check(connection, "product-1", "green", green_port, payments=Payments()))
        flip(connection, "product-1", "blue")
        flipped = flip(connection, "product-1", "green")
        self.assertEqual(flipped["live_version_id"], "green")
        self.assertEqual(flipped["previous_version_id"], "blue")
        body = self.proxy.deliver(self._delivery("product-1", "req-new"), connection)
        self.assertEqual(body["served_by_version"], "green")
        self.assertEqual(body["status"], "handled")
        self.assertTrue(self.supervisor.running("product-1", "blue"))
        socket.create_connection((BIND, check_port), 1).close()
        connection.close()

    def test_reader_loads_the_pointer_as_the_first_statement(self):
        connection = self._connect()
        self._release(connection, "product-1", "blue")
        connection.commit()
        self._make_live(connection, "product-1", "blue")
        traced = Trace(connection)
        self.proxy.deliver(self._delivery("product-1", "req-1"), traced)
        first = _first_in_transaction(traced.statements)
        self.assertTrue(first.upper().startswith("SELECT"))
        self.assertIn("live_version_id", first)
        self.assertIn("live_pointers", first)
        connection.close()

    def test_live_delivery_names_that_version_and_a_ninth_still_finishes(self):
        connection = self._connect()
        self._release(connection, "product-1", "blue")
        self._deadline(connection, "product-1", "10")
        connection.commit()
        self._make_live(connection, "product-1", "blue", sleep="0.2")
        one = self.proxy.deliver(self._delivery("product-1", "req-one"), connection)
        self.assertEqual(one["served_by_version"], "blue")
        self.assertEqual(one["summary"], "decline")
        latency = connection.execute(
            "SELECT latency FROM deliveries WHERE request_id = 'req-one'"
        ).fetchone()[0]
        self.assertGreaterEqual(int(latency), 200)
        errors = []
        bodies = []

        def run(number):
            own = self._connect()
            try:
                bodies.append(
                    self.proxy.deliver(
                        self._delivery("product-1", "req-%s" % number),
                        own,
                    )
                )
            except Exception as error:
                errors.append(error)
            finally:
                own.close()

        threads = [threading.Thread(target=run, args=(number,)) for number in range(9)]
        for thread in threads:
            thread.start()
        self._join(threads, 10)
        self.assertEqual(errors, [])
        self.assertEqual(len(bodies), 9)
        ids = _ids(self._hits("blue"))
        self.assertEqual(ids.count("req-one"), 1)
        for number in range(9):
            self.assertEqual(ids.count("req-%s" % number), 1)
        for body in bodies:
            self.assertEqual(body["status"], "handled")
            self.assertEqual(body["served_by_version"], "blue")
        connection.close()

    def test_full_limit_rejects_without_calling_the_app(self):
        proxy = ReleaseProxy(self.supervisor, limit=1)
        self.assertTrue(proxy._slots.acquire(timeout=1))
        connection = self._connect()
        self._release(connection, "product-1", "blue")
        self._deadline(connection, "product-1", "0.3")
        connection.commit()
        self._make_live(connection, "product-1", "blue")
        try:
            body = proxy.deliver(self._delivery("product-1", "extra"), connection)
        finally:
            proxy._slots.release()
        self.assertEqual(body["status"], "rejected")
        self.assertEqual(body["summary"], "deadline missed")
        self.assertEqual(_ids(self._hits("blue")), [])
        connection.close()

    def test_slow_call_is_rejected_once_when_the_deadline_passes(self):
        connection = self._connect()
        self._release(connection, "product-1", "blue")
        self._deadline(connection, "product-1", "0.4")
        connection.commit()
        self._make_live(connection, "product-1", "blue", sleep="1")
        body = self.proxy.deliver(self._delivery("product-1", "req-late"), connection)
        self.assertEqual(body["status"], "rejected")
        self.assertEqual(body["summary"], "deadline missed")
        self.assertEqual(body["served_by_version"], "blue")
        ids = [row["request_id"] for row in self._hits("blue") if row["path"] == "/deliver"]
        self.assertEqual(ids, ["req-late"])
        connection.close()

    def test_duplicate_while_in_flight_shares_one_call(self):
        connection = self._connect()
        self._release(connection, "product-1", "blue")
        connection.commit()
        self._make_live(connection, "product-1", "blue", sleep="0.4")
        bodies = []
        errors = []
        started = threading.Event()

        def run():
            own = self._connect()
            try:
                if not started.is_set():
                    started.set()
                else:
                    started.wait(2)
                bodies.append(
                    self.proxy.deliver(self._delivery("product-1", "req-same"), own)
                )
            except Exception as error:
                errors.append(error)
            finally:
                own.close()

        first = threading.Thread(target=run)
        second = threading.Thread(target=run)
        first.start()
        self._wait_until(started.is_set, 2)
        second.start()
        self._join([first, second], 5)
        self.assertEqual(errors, [])
        self.assertEqual(len(bodies), 2)
        self.assertEqual(bodies[0], bodies[1])
        self.assertEqual(bodies[0]["status"], "handled")
        ids = [row["request_id"] for row in self._hits("blue") if row["path"] == "/deliver"]
        self.assertEqual(ids, ["req-same"])
        connection.close()

    def test_flip_mid_call_keeps_the_pin_and_a_new_id_uses_green(self):
        connection = self._connect()
        self._release(connection, "product-1", "blue")
        self._release(connection, "product-1", "green")
        connection.commit()
        self._make_live(connection, "product-1", "blue", sleep="0.6")
        self._boot(connection, "product-1", "green", sleep="0")
        self.assertTrue(
            check(
                connection,
                "product-1",
                "green",
                self._process_row(connection, "product-1", "green")["port"],
                payments=Payments(),
            )
        )
        holder = {}
        errors = []

        def run():
            own = self._connect()
            try:
                holder["body"] = self.proxy.deliver(
                    self._delivery("product-1", "req-pinned"),
                    own,
                )
            except Exception as error:
                errors.append(error)
            finally:
                own.close()

        thread = threading.Thread(target=run)
        thread.start()
        self._wait_until(lambda: _ids(self._hits("blue")) == ["req-pinned"], 3)
        flip(connection, "product-1", "green")
        self._join([thread], 5)
        self.assertEqual(errors, [])
        self.assertEqual(holder["body"]["served_by_version"], "blue")
        self.assertNotIn("req-pinned", _ids(self._hits("green")))
        self.assertTrue(self.supervisor.running("product-1", "blue"))
        fresh = self.proxy.deliver(self._delivery("product-1", "req-after"), connection)
        self.assertEqual(fresh["served_by_version"], "green")
        self.assertIn("req-after", _ids(self._hits("green")))
        connection.close()

    def test_five_in_flight_survive_the_flip_and_stop_waits_for_drain(self):
        connection = self._connect()
        self._release(connection, "product-1", "blue")
        self._release(connection, "product-1", "green")
        connection.commit()
        self._make_live(connection, "product-1", "blue", sleep="0.5")
        self._boot(connection, "product-1", "green")
        self.assertTrue(
            check(
                connection,
                "product-1",
                "green",
                self._process_row(connection, "product-1", "green")["port"],
                payments=Payments(),
            )
        )
        errors = []

        def run(number):
            own = self._connect()
            try:
                self.proxy.deliver(self._delivery("product-1", "req-%s" % number), own)
            except Exception as error:
                errors.append(error)
            finally:
                own.close()

        threads = [threading.Thread(target=run, args=(number,)) for number in range(5)]
        for thread in threads:
            thread.start()
        self._wait_until(lambda: len(_ids(self._hits("blue"))) == 5, 3)
        self.assertGreater(in_flight_count(connection, "product-1", "blue"), 0)
        flip(connection, "product-1", "green")
        self.assertTrue(self.supervisor.running("product-1", "blue"))
        self._join(threads, 5)
        self.assertEqual(errors, [])
        rows = connection.execute(
            "SELECT request_id, status, flight, first_result FROM deliveries "
            "WHERE product_id = ? AND served_by_version = ? ORDER BY request_id",
            ("product-1", "blue"),
        ).fetchall()
        self.assertEqual(len(rows), 5)
        for row in rows:
            self.assertEqual(row["status"], "handled")
            self.assertEqual(row["flight"], "done")
            self.assertTrue(row["first_result"])
        self.assertEqual(in_flight_count(connection, "product-1", "blue"), 0)
        self.supervisor.stop("product-1", "blue")
        self.assertFalse(self.supervisor.running("product-1", "blue"))
        connection.close()

    def test_a_delivery_during_the_flip_has_one_row(self):
        connection = self._connect()
        self._release(connection, "product-1", "blue")
        self._release(connection, "product-1", "green")
        connection.commit()
        self._make_live(connection, "product-1", "blue", sleep="0.3")
        self._boot(connection, "product-1", "green")
        self.assertTrue(
            check(
                connection,
                "product-1",
                "green",
                self._process_row(connection, "product-1", "green")["port"],
                payments=Payments(),
            )
        )
        holder = {}
        errors = []

        def deliver():
            own = self._connect()
            try:
                holder["body"] = self.proxy.deliver(
                    self._delivery("product-1", "req-race"),
                    own,
                )
            except Exception as error:
                errors.append(error)
            finally:
                own.close()

        def switch():
            own = self._connect()
            try:
                flip(own, "product-1", "green")
            except Exception as error:
                errors.append(error)
            finally:
                own.close()

        first = threading.Thread(target=deliver)
        second = threading.Thread(target=switch)
        first.start()
        second.start()
        self._join([first, second], 5)
        self.assertEqual(errors, [])
        count = connection.execute(
            "SELECT COUNT(*) AS n FROM deliveries WHERE product_id = ? AND request_id = ?",
            ("product-1", "req-race"),
        ).fetchone()["n"]
        self.assertEqual(count, 1)
        self.assertIn(holder["body"]["served_by_version"], ("blue", "green"))
        self.assertEqual(holder["body"]["status"], "handled")
        connection.close()

    def test_deploy_marks_complete_once_after_smoke_declines(self):
        connection = self._connect()
        self._order(connection, "product-1", "v1", "order-1", image_digest="sha256:abc")
        world = World()
        result = finish_deploy(
            connection,
            "order-1",
            "v1",
            self._command(),
            world,
            self.supervisor,
            self.proxy,
            app_token="app-token",
            extra_env=self._env("v1"),
        )
        self.assertEqual(result["state"], "live")
        self.assertEqual(self._state(connection, "order-1"), "live")
        self.assertEqual(live_version("product-1", connection), "v1")
        self.assertEqual(len(world.calls), 1)
        call = world.calls[0]
        self.assertEqual(call["tool"], "mark_build_complete")
        self.assertEqual(call["token"], "factory")
        release = call["payload"]["release"]
        self.assertEqual(release["version"], "v1")
        self.assertEqual(release["image_digest"], "sha256:abc")
        self.assertNotIn("webhook_url", release)
        smoke = connection.execute(
            "SELECT status, summary, served_by_version FROM deliveries "
            "WHERE request_id = ?",
            ("smoke-v1",),
        ).fetchone()
        self.assertEqual(smoke["status"], "handled")
        self.assertEqual(smoke["summary"], "decline")
        self.assertEqual(smoke["served_by_version"], "v1")
        connection.close()

    def test_failed_smoke_does_not_mark_and_restores_the_pointer(self):
        connection = self._connect()
        self._order(connection, "product-1", "v1", "order-1")
        self._release(connection, "product-1", "previous")
        connection.commit()
        self._make_live(connection, "product-1", "previous")
        world = World()
        result = finish_deploy(
            connection,
            "order-1",
            "v1",
            self._command(),
            world,
            self.supervisor,
            self.proxy,
            extra_env=self._env("v1", mode="refund"),
        )
        self.assertEqual(result["state"], "failed")
        self.assertEqual(world.calls, [])
        self.assertEqual(self._state(connection, "order-1"), "failed")
        self.assertEqual(live_version("product-1", connection), "previous")
        connection.close()

    def test_failed_smoke_with_no_previous_clears_the_pointer(self):
        connection = self._connect()
        self._order(connection, "product-1", "v1", "order-1")
        world = World()
        result = finish_deploy(
            connection,
            "order-1",
            "v1",
            self._command(),
            world,
            self.supervisor,
            self.proxy,
            extra_env=self._env("v1", mode="refund"),
        )
        self.assertEqual(result["state"], "failed")
        self.assertEqual(world.calls, [])
        self.assertIsNone(live_version("product-1", connection))
        connection.close()

    def test_failed_health_does_not_flip_or_mark(self):
        connection = self._connect()
        self._order(connection, "product-1", "v1", "order-1")
        world = World()
        result = finish_deploy(
            connection,
            "order-1",
            "v1",
            self._command(),
            world,
            self.supervisor,
            self.proxy,
            extra_env=self._env("v1", mode="bad-health"),
        )
        self.assertEqual(result["state"], "failed")
        self.assertEqual(world.calls, [])
        self.assertIsNone(live_version("product-1", connection))
        self.assertEqual(self._state(connection, "order-1"), "failed")
        connection.close()

    def test_digest_without_a_process_command_is_refused(self):
        connection = self._connect()
        self._order(connection, "product-1", "v1", "order-1", image_digest="sha256:abc")
        world = World()
        with self.assertRaises(ValueError) as raised:
            finish_deploy(
                connection,
                "order-1",
                "v1",
                None,
                world,
                self.supervisor,
                self.proxy,
            )
        self.assertEqual(str(raised.exception), NOT_CONFIGURED)
        self.assertEqual(world.calls, [])
        self.assertEqual(self._state(connection, "order-1"), "testing")
        connection.close()

    def test_proxy_sends_the_app_token_and_not_the_factory_token(self):
        connection = self._connect()
        self._release(connection, "product-1", "blue")
        connection.commit()
        previous = os.environ.get("FACTORY_TOKEN")
        os.environ["FACTORY_TOKEN"] = "factory-secret"
        token = "app-tok"
        try:
            self._make_live(connection, "product-1", "blue", app_token=token)
            body = self.proxy.deliver(
                self._delivery("product-1", "req-auth", payload={"ticket_id": "t-1"}),
                connection,
            )
        finally:
            if previous is None:
                os.environ.pop("FACTORY_TOKEN", None)
            else:
                os.environ["FACTORY_TOKEN"] = previous
        self.assertEqual(body["status"], "handled")
        hit = [row for row in self._hits("blue") if row["path"] == "/deliver"][0]
        self.assertEqual(hit["authorization"], "Bearer " + token)
        self.assertIsNone(hit["factory"])
        self.assertEqual(hit["keys"], ["kind", "payload", "request_id", "virtual_now"])
        self.assertNotIn("factory-secret", json.dumps(hit))
        connection.close()

    def _connect(self):
        connection = connect(self.database)
        connection.execute("PRAGMA busy_timeout = 5000")
        apply(connection)
        return connection

    def _command(self):
        return [sys.executable, self.script]

    def _env(self, name, mode="pass", sleep="0"):
        return {
            "HARNESS_STUB_MODE": mode,
            "HARNESS_STUB_SLEEP": sleep,
            "HARNESS_STUB_SEEN": os.path.join(self.root, "seen-%s" % name),
        }

    def _release(self, connection, product_id, version, image_digest=None):
        connection.execute(
            "INSERT OR IGNORE INTO products (product_id) VALUES (?)",
            (product_id,),
        )
        add_release(
            product_id,
            version,
            "https://git.example/app",
            "sha-" + version,
            image_digest=image_digest,
            connection=connection,
        )

    def _order(self, connection, product_id, version, order_id, image_digest=None):
        self._release(connection, product_id, version, image_digest=image_digest)
        connection.execute(
            "INSERT INTO orders (order_id, product_id, state) VALUES (?, ?, 'testing')",
            (order_id, product_id),
        )
        record(connection, order_id, True, [], 1)
        connection.commit()

    def _deadline(self, connection, product_id, seconds):
        connection.execute(
            "INSERT INTO runs (run_id, deadline_seconds) VALUES (?, ?)",
            ("run-" + product_id, seconds),
        )
        connection.execute(
            "INSERT INTO orders (order_id, run_id, product_id, state) "
            "VALUES (?, ?, ?, 'testing')",
            ("order-" + product_id, "run-" + product_id, product_id),
        )

    def _boot(self, connection, product_id, version, mode="pass", sleep="0", app_token=None):
        return self.supervisor.start(
            connection,
            product_id,
            version,
            self._command(),
            app_token=app_token,
            extra_env=self._env(version, mode=mode, sleep=sleep),
        )

    def _make_live(self, connection, product_id, version, mode="pass", sleep="0", app_token=None):
        started = self._boot(
            connection,
            product_id,
            version,
            mode=mode,
            sleep=sleep,
            app_token=app_token,
        )
        self.assertTrue(
            check(
                connection,
                product_id,
                version,
                started["port"],
                payments=Payments(),
            )
        )
        flip(connection, product_id, version)
        return started

    def _delivery(self, product_id, request_id, payload=None):
        return {
            "product_id": product_id,
            "request_id": request_id,
            "kind": "ticket.created",
            "virtual_now": "2026-12-14T00:00:00Z",
            "payload": {"ticket_id": "t-1"} if payload is None else payload,
        }

    def _process_row(self, connection, product_id, version):
        return connection.execute(
            "SELECT pid, port, healthy FROM releases WHERE product_id = ? AND version = ?",
            (product_id, version),
        ).fetchone()

    def _healthy(self, connection, product_id, version):
        return bool(self._process_row(connection, product_id, version)["healthy"])

    def _state(self, connection, order_id):
        return connection.execute(
            "SELECT state FROM orders WHERE order_id = ?",
            (order_id,),
        ).fetchone()["state"]

    def _hits(self, name):
        path = os.path.join(self.root, "seen-%s" % name)
        if not os.path.exists(path):
            return []
        rows = []
        with open(path) as handle:
            for line in handle:
                line = line.strip()
                if line:
                    rows.append(json.loads(line))
        return rows

    def _join(self, threads, timeout):
        for thread in threads:
            thread.join(timeout)
            self.assertFalse(thread.is_alive())

    def _wait_until(self, predicate, timeout):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if predicate():
                return
            time.sleep(0.02)
        self.fail("timed out")


def _ids(rows):
    return [row["request_id"] for row in rows if row.get("path") == "/deliver"]


def _first_in_transaction(statements):
    inside = False
    for sql in statements:
        if sql.upper().startswith("BEGIN"):
            inside = True
            continue
        if inside:
            return sql
    raise AssertionError("no statement inside the transaction")


def _alive(pid):
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


if __name__ == "__main__":
    unittest.main()
