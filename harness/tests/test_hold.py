"""New tickets wait while a change order builds, then go to the new version."""

import json
import os
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from harness.migrate import apply, connect
from harness.runtime.hold import HELD_SUMMARY, HOLD_SECONDS, change_in_progress, release_held
from harness.runtime.proxy import ReleaseProxy


class _App(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])).decode("utf-8"))
        self.server.seen.append((body, self.headers.get("Authorization")))
        data = json.dumps({"request_id": body["request_id"], "status": "handled",
                           "summary": "closed"}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        return


def _stamp(seconds_ago):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - seconds_ago))


class HoldTest(unittest.TestCase):
    def setUp(self):
        handle, self.path = tempfile.mkstemp(suffix=".sqlite")
        os.close(handle)
        self.connection = connect(self.path)
        apply(self.connection)
        c = self.connection
        c.execute("INSERT INTO runs (run_id, factory_token, app_token) VALUES ('run-1', 'f', 'app-tok')")
        c.execute("INSERT INTO products (product_id, client_name, run_id) VALUES ('p-1', 'Client', 'run-1')"
                  if self._has_run_column() else
                  "INSERT INTO products (product_id, client_name) VALUES ('p-1', 'Client')")
        c.execute("INSERT INTO orders (order_id, run_id, kind, product_id, state, accepted_at) "
                  "VALUES ('o-1', 'run-1', 'new_product', 'p-1', 'live', ?)", (_stamp(600),))
        self.server = HTTPServer(("127.0.0.1", 0), _App)
        self.server.seen = []
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        port = self.server.server_address[1]
        for version in ("1.0.0", "1.1.0"):
            c.execute("INSERT INTO releases (product_id, version, repo_url, commit_sha, port, healthy) "
                      "VALUES ('p-1', ?, 'file:///x', 'abc', ?, 1)", (version, port))
        c.execute("INSERT INTO live_pointers (product_id, live_version_id) VALUES ('p-1', '1.0.0')")
        c.commit()
        self.proxy = ReleaseProxy(None)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.connection.close()
        os.unlink(self.path)

    def _has_run_column(self):
        return "run_id" in [row[1] for row in self.connection.execute("PRAGMA table_info(products)")]

    def _change(self, state="building", seconds_ago=5):
        self.connection.execute(
            "INSERT INTO orders (order_id, run_id, kind, product_id, state, accepted_at) "
            "VALUES ('chg-1', 'run-1', 'change', 'p-1', ?, ?)", (state, _stamp(seconds_ago)))
        self.connection.commit()

    def _ticket(self, request_id, kind="ticket.created"):
        return {"product_id": "p-1", "request_id": request_id, "kind": kind,
                "virtual_now": "2027-03-14T05:00:00Z", "payload": {"ticket_id": "RR-1018"}}

    def test_no_change_no_hold(self):
        self.assertFalse(change_in_progress(self.connection, "p-1"))
        body = self.proxy.deliver(self._ticket("req-1"), self.connection)
        self.assertEqual((body["status"], body["served_by_version"]), ("handled", "1.0.0"))

    def test_a_ticket_during_a_change_is_deferred_and_the_app_is_not_called(self):
        self._change()
        body = self.proxy.deliver(self._ticket("req-2"), self.connection)
        self.assertEqual((body["status"], body["summary"]), ("deferred", HELD_SUMMARY))
        self.assertEqual(self.server.seen, [])
        again = self.proxy.deliver(self._ticket("req-2"), self.connection)
        self.assertEqual(again, body)

    def test_events_and_the_deploys_own_smoke_are_not_held(self):
        self._change()
        event = self.proxy.deliver(self._ticket("req-3", kind="webhook"), self.connection)
        self.assertEqual(event["status"], "handled")
        smoke = self.proxy.deliver(self._ticket("smoke-1.1.0"), self.connection, hold=False)
        self.assertEqual(smoke["status"], "handled")

    def test_a_stuck_or_settled_change_holds_nothing(self):
        self._change(seconds_ago=HOLD_SECONDS + 60)
        self.assertFalse(change_in_progress(self.connection, "p-1"))
        self.connection.execute("UPDATE orders SET accepted_at = ?, state = 'live' WHERE order_id = 'chg-1'",
                                (_stamp(5),))
        self.assertFalse(change_in_progress(self.connection, "p-1"))

    def test_held_tickets_go_to_the_new_version_once_it_is_live(self):
        self._change()
        self.proxy.deliver(self._ticket("req-4"), self.connection)
        self.proxy.deliver(self._ticket("req-5"), self.connection)
        self.connection.execute("UPDATE live_pointers SET live_version_id = '1.1.0' WHERE product_id = 'p-1'")
        self.connection.execute("UPDATE orders SET state = 'live' WHERE order_id = 'chg-1'")
        self.connection.commit()
        self.assertEqual(release_held(self.connection, self.proxy, "p-1"), 2)
        sent = [body["request_id"] for body, _token in self.server.seen]
        self.assertEqual(sent, ["req-4", "req-5"])
        self.assertTrue(all(token == "Bearer app-tok" for _body, token in self.server.seen))
        rows = self.connection.execute(
            "SELECT request_id, flight, served_by_version, summary FROM deliveries ORDER BY id").fetchall()
        self.assertEqual([(r["flight"], r["served_by_version"]) for r in rows],
                         [("released", "1.1.0"), ("released", "1.1.0")])
        self.assertIn("then closed", rows[0]["summary"])
        self.assertEqual(release_held(self.connection, self.proxy, "p-1"), 0)


if __name__ == "__main__":
    unittest.main()
