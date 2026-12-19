import json
import logging
import os
import socket
import tempfile
import unittest

from harness.front_door.registry import build_registry
from harness.front_door.relay import (
    HttpRelayTransport,
    RelayCallError,
    _RefuseRedirect,
    run,
)
from harness.log import emit

_KEY = "relay-key-value"


class _SocketSpy(object):
    def __init__(self):
        self.created = []
        self._original = None

    def __enter__(self):
        self._original = socket.socket
        created = self.created
        original = self._original

        def wrapped(*args, **kwargs):
            created.append(args)
            return original(*args, **kwargs)

        socket.socket = wrapped
        return self

    def __exit__(self, exc_type, exc, tb):
        socket.socket = self._original
        return False


class _FakeRelay(object):
    def __init__(self, items, acked=True):
        self._items = list(items)
        self._acked = acked
        self.acked = []
        self.replies = []
        self.waits = []

    def inbox_next(self, wait_s):
        self.waits.append(wait_s)
        if not self._items:
            return None
        return self._items.pop(0)

    def inbox_ack(self, message_id):
        self.acked.append(message_id)
        return {"acked": self._acked}

    def reply(self, message_id, output=None, error=None):
        self.replies.append(
            {"message_id": message_id, "output": output, "error": error}
        )
        return {"status": "accepted"}


class _Headers(object):
    def __init__(self, values):
        self._values = {}
        for key, value in values.items():
            self._values[key.lower()] = value

    def get(self, name, default=None):
        return self._values.get(name.lower(), default)


class _Response(object):
    def __init__(self, body, headers):
        self._body = body
        self.headers = _Headers(headers)

    def read(self):
        return self._body

    def close(self):
        return None


class _Scripted(object):
    def __init__(self, responses):
        self._responses = list(responses)
        self.requests = []

    def __call__(self, request, timeout=None):
        self.requests.append((request, timeout))
        return self._responses.pop(0)


def _keyed():
    return {"SIMHOURS_RELAY_KEY": _KEY}


def _json_response(payload, session=None):
    headers = {"Content-Type": "application/json"}
    if session:
        headers["Mcp-Session-Id"] = session
    return _Response(json.dumps(payload).encode("utf-8"), headers)


def _tool_payload(body):
    return {
        "jsonrpc": "2.0",
        "id": 1,
        "result": {
            "content": [{"type": "text", "text": json.dumps(body)}],
            "isError": False,
        },
    }


class RelayLoopTest(unittest.TestCase):
    def test_describe_call_replies_with_contract_version(self):
        fake = _FakeRelay(
            [
                {
                    "message_id": "m-describe",
                    "kind": "call",
                    "name": "describe",
                    "arguments": {},
                    "webhook-id": "wh-describe",
                    "timestamp": "100",
                    "signature": "sig-a",
                }
            ]
        )
        with _SocketSpy() as sockets:
            with self.assertLogs("harness", level=logging.INFO) as captured:
                served = run(_keyed(), transport=fake, rounds=1)
        self.assertEqual(served, 1)
        self.assertEqual(sockets.created, [])
        self.assertEqual(fake.waits, [20])
        self.assertEqual(fake.acked, ["m-describe"])
        reply = fake.replies[0]
        self.assertEqual(reply["output"]["contract_version"], "1")
        self.assertIsNone(reply["error"])
        text = "\n".join(captured.output)
        self.assertNotIn(_KEY, text)
        self.assertNotIn("sig-a", text)

    def test_health_call_replies_with_contract_version(self):
        fake = _FakeRelay([{"message_id": "h1", "kind": "health"}])
        run(_keyed(), transport=fake, rounds=1)
        self.assertEqual(fake.replies[0]["output"]["contract_version"], "1")
        self.assertIsNone(fake.replies[0]["error"])

    def test_call_fields_are_read_from_the_envelope(self):
        calls = []
        registry = build_registry()

        def handler(arguments):
            calls.append(arguments)
            return {"accepted": True}

        registry.handlers["submit_order"] = handler
        fake = _FakeRelay(
            [
                {
                    "message_id": "m1",
                    "kind": "call",
                    "name": "submit_order",
                    "arguments": {},
                    "input": {"order_id": "from-input", "kind": "new_product"},
                },
                {
                    "message_id": "m2",
                    "kind": "call",
                    "tool": "submit_order",
                    "payload": {
                        "name": "submit_order",
                        "arguments": {"order_id": "from-payload"},
                    },
                },
                {
                    "message_id": "m3",
                    "kind": "call",
                    "name": "submit_order",
                    "order_id": "from-item",
                    "run_id": "run-1",
                    "order_kind": "change",
                },
                {
                    "message_id": "m4",
                    "kind": "call",
                    "name": "submit_order",
                    "jsonrpc": {
                        "method": "tools/call",
                        "params": {
                            "name": "submit_order",
                            "arguments": {"order_id": "from-rpc"},
                        },
                    },
                },
            ]
        )
        run(_keyed(), transport=fake, registry=registry, rounds=4)
        self.assertEqual(
            calls,
            [
                {"order_id": "from-input", "kind": "new_product"},
                {"order_id": "from-payload"},
                {"order_id": "from-item", "run_id": "run-1", "kind": "change"},
                {"order_id": "from-rpc"},
            ],
        )
        for reply in fake.replies:
            self.assertIsNone(reply["error"])

    def test_params_and_string_arguments_reach_the_handler(self):
        calls = []
        registry = build_registry()

        def handler(arguments):
            calls.append(arguments)
            return {"accepted": True}

        registry.handlers["submit_order"] = handler
        fake = _FakeRelay(
            [
                {
                    "message_id": "m1",
                    "kind": "call",
                    "name": "submit_order",
                    "arguments": "{\"order_id\": \"o1\"}",
                },
                {
                    "message_id": "m2",
                    "kind": "call",
                    "params": {
                        "name": "submit_order",
                        "arguments": {"order_id": "o2"},
                    },
                },
            ]
        )
        run(_keyed(), transport=fake, registry=registry, rounds=2)
        self.assertEqual(calls, [{"order_id": "o1"}, {"order_id": "o2"}])
        self.assertIs(fake.replies[0]["output"]["accepted"], True)
        self.assertIsNone(fake.replies[0]["error"])
        self.assertIsNone(fake.replies[1]["error"])

    def test_refused_submit_order_is_an_output_object(self):
        fake = _FakeRelay(
            [
                {
                    "message_id": "m1",
                    "kind": "call",
                    "name": "submit_order",
                    "arguments": {},
                }
            ]
        )
        run(_keyed(), transport=fake, rounds=1)
        reply = fake.replies[0]
        self.assertIs(reply["output"]["accepted"], False)
        self.assertIn("order_id", reply["output"]["message"])
        self.assertIsNone(reply["error"])

    def test_submit_order_call_is_accepted(self):
        handle = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
        path = handle.name
        handle.close()
        previous = os.environ.get("HARNESS_DATABASE_URL")
        os.environ["HARNESS_DATABASE_URL"] = path
        fake = _FakeRelay(
            [
                {
                    "message_id": "m1",
                    "kind": "call",
                    "name": "submit_order",
                    "arguments": {
                        "order_id": "order-1",
                        "run_id": "run-1",
                        "kind": "new_product",
                        "client_name": "Example Goods",
                        "request_text": "We want a returns desk.",
                        "world": {
                            "mcp_url": "http://synthetic.example/mcp",
                            "factory_token": "factory-token-value",
                            "app_token": "app-token-value",
                            "expires_at": "2026-12-31T00:00:00Z",
                        },
                        "virtual_now": "2026-01-01T00:00:00Z",
                    },
                }
            ]
        )
        try:
            run(_keyed(), transport=fake, rounds=1)
        finally:
            if previous is None:
                os.environ.pop("HARNESS_DATABASE_URL", None)
            else:
                os.environ["HARNESS_DATABASE_URL"] = previous
            os.unlink(path)
        reply = fake.replies[0]
        self.assertIs(reply["output"]["accepted"], True)
        self.assertTrue(reply["output"]["product_id"])
        self.assertIsNone(reply["error"])
        encoded = json.dumps(reply)
        self.assertNotIn("factory-token-value", encoded)
        self.assertNotIn("app-token-value", encoded)

    def test_nested_call_name_reaches_describe(self):
        fake = _FakeRelay(
            [
                {
                    "message_id": "m-nested",
                    "kind": "call",
                    "call": {"name": "describe", "arguments": {}},
                }
            ]
        )
        run(_keyed(), transport=fake, rounds=1)
        self.assertEqual(fake.replies[0]["output"]["contract_version"], "1")

    def test_repeated_webhook_id_returns_the_first_result(self):
        for tool, first in (
            ("deliver", {"request_id": "r1", "status": "handled"}),
            ("submit_order", {"accepted": True, "product_id": "p1"}),
        ):
            with self.subTest(tool=tool):
                calls = []

                def handler(arguments, calls=calls, first=first):
                    calls.append(arguments)
                    return dict(first)

                registry = build_registry()
                registry.handlers[tool] = handler
                items = []
                for message_id, timestamp, signature in (
                    ("m1", "100", "sig-one"),
                    ("m2", "900", "sig-two"),
                ):
                    items.append(
                        {
                            "message_id": message_id,
                            "kind": "call",
                            "name": tool,
                            "arguments": {"request_id": "r1"},
                            "webhook-id": "wh-retry",
                            "timestamp": timestamp,
                            "signature": signature,
                        }
                    )
                fake = _FakeRelay(items)
                with self.assertLogs("harness", level=logging.INFO) as captured:
                    run(_keyed(), transport=fake, registry=registry, rounds=2)
                self.assertEqual(len(calls), 1)
                self.assertEqual(fake.replies[0]["output"], first)
                self.assertEqual(fake.replies[1]["output"], first)
                self.assertIsNone(fake.replies[0]["error"])
                self.assertIsNone(fake.replies[1]["error"])
                self.assertEqual(
                    [reply["message_id"] for reply in fake.replies], ["m1", "m2"]
                )
                text = "\n".join(captured.output)
                self.assertNotIn(_KEY, text)
                self.assertNotIn("sig-one", text)
                self.assertNotIn("sig-two", text)

    def test_webhook_and_probe_do_not_call_factory_tools(self):
        registry = build_registry()
        called = []
        for name, handler in list(registry.handlers.items()):

            def wrapped(arguments, name=name, handler=handler):
                called.append(name)
                return handler(arguments)

            registry.handlers[name] = wrapped
        fake = _FakeRelay(
            [
                {"message_id": "w1", "kind": "webhook", "webhook-id": "evt-1"},
                {"message_id": "p1", "kind": "probe"},
            ]
        )
        run(_keyed(), transport=fake, registry=registry, rounds=2)
        self.assertEqual(called, [])
        self.assertEqual(fake.replies[0]["output"], {"accepted": True})
        self.assertEqual(fake.replies[1]["output"], {"accepted": True})

    def test_nack_does_not_run_the_handler(self):
        calls = []
        registry = build_registry()

        def handler(arguments):
            calls.append(arguments)
            return {"contract_version": "1"}

        registry.handlers["describe"] = handler
        fake = _FakeRelay(
            [{"message_id": "m1", "kind": "call", "name": "describe"}],
            acked=False,
        )
        run(_keyed(), transport=fake, registry=registry, rounds=1)
        self.assertEqual(calls, [])
        self.assertEqual(fake.replies, [])

    def test_missing_relay_key_opens_no_port(self):
        class Exploding(object):
            def inbox_next(self, wait_s):
                raise AssertionError("transport called")

        for environ in ({}, {"SIMHOURS_RELAY_KEY": "  \n"}):
            with self.subTest(environ=environ):
                with _SocketSpy() as sockets:
                    with self.assertRaises(SystemExit) as caught:
                        run(environ, transport=Exploding())
                self.assertEqual(caught.exception.code, 1)
                self.assertEqual(sockets.created, [])

    def test_missing_relay_url_opens_no_port(self):
        with _SocketSpy() as sockets:
            with self.assertRaises(SystemExit) as caught:
                run(_keyed())
        self.assertEqual(caught.exception.code, 1)
        self.assertEqual(sockets.created, [])

    def test_relay_key_log_field_is_redacted(self):
        line = emit("info", event="startup", relay_key=_KEY)
        self.assertEqual(json.loads(line)["relay_key"], {"length": len(_KEY)})
        self.assertNotIn(_KEY, line)


class RelayDialTest(unittest.TestCase):
    def test_inbox_next_sends_the_relay_key_and_parses_the_item(self):
        item = {"message_id": "m1", "kind": "health"}
        scripted = _Scripted(
            [
                _json_response(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "result": {"protocolVersion": "2025-06-18"},
                    },
                    session="session-1",
                ),
                _Response(b"", {}),
                _json_response(_tool_payload({"item": item}), session="session-1"),
            ]
        )
        transport = HttpRelayTransport(
            "https://sim.example/api/mcp/relay",
            _KEY,
            urlopen=scripted,
        )
        with self.assertLogs("harness", level=logging.DEBUG) as captured:
            logging.getLogger("harness").debug("dial")
            found = transport.inbox_next(20)
        self.assertEqual(found, item)
        self.assertEqual(len(scripted.requests), 3)
        methods = []
        for request, timeout in scripted.requests:
            body = json.loads(request.data.decode("utf-8"))
            methods.append(body.get("method"))
            self.assertEqual(request.get_header("Authorization"), " ".join(("Bearer", _KEY)))
            self.assertNotIn("webhook-signature", request.headers)
            self.assertNotIn(_KEY, request.data.decode("utf-8"))
        self.assertEqual(methods, ["initialize", "notifications/initialized", "tools/call"])
        call = json.loads(scripted.requests[2][0].data.decode("utf-8"))
        self.assertEqual(call["params"]["name"], "endpoint_inbox_next")
        self.assertEqual(call["params"]["arguments"], {"wait_s": 20})
        self.assertEqual(scripted.requests[2][1], 35)
        self.assertEqual(scripted.requests[2][0].get_header("Mcp-session-id"), "session-1")
        text = "\n".join(captured.output)
        self.assertNotIn(_KEY, text)

    def test_sse_tool_result_is_the_item(self):
        item = {"message_id": "m9", "kind": "probe"}
        payload = _tool_payload({"item": item})
        body = ("event: message\ndata: %s\n\n" % json.dumps(payload)).encode("utf-8")
        scripted = _Scripted(
            [
                _json_response(
                    {"jsonrpc": "2.0", "id": 1, "result": {}},
                    session="session-1",
                ),
                _Response(b"", {}),
                _Response(body, {"Content-Type": "text/event-stream"}),
            ]
        )
        transport = HttpRelayTransport(
            "https://sim.example/api/mcp/relay",
            _KEY,
            urlopen=scripted,
        )
        self.assertEqual(transport.inbox_next(0), item)

    def test_redirect_is_refused(self):
        with self.assertRaises(RelayCallError):
            _RefuseRedirect().redirect_request(
                None, None, 302, "found", {}, "https://other.example/relay"
            )


if __name__ == "__main__":
    unittest.main()


class WebhookForwardTest(unittest.TestCase):
    def _registry(self, calls):
        registry = build_registry()

        def deliver(arguments):
            calls.append(arguments)
            return {"status": "handled", "summary": "paid", "served_by_version": "1.0.0"}

        registry.handlers["deliver"] = deliver
        return registry

    def _item(self, message_id, webhook_id):
        return {
            "message_id": message_id,
            "kind": "webhook",
            "webhook_id": webhook_id,
            "run_id": "run-1",
            "product_id": "prod-1",
            "body": {
                "type": "approval.decided",
                "timestamp": "2026-12-14T15:00:00Z",
                "data": {"approval_id": "apv-1", "decision": "approved", "amount": 41200},
            },
        }

    def test_an_event_becomes_one_delivery_keyed_by_its_webhook_id(self):
        calls = []
        fake = _FakeRelay([self._item("w1", "evt-1")])
        with tempfile.TemporaryDirectory() as folder:
            environ = dict(_keyed(), HARNESS_DATABASE_URL=os.path.join(folder, "h.sqlite"))
            run(environ, transport=fake, registry=self._registry(calls), rounds=1)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["request_id"], "webhook:evt-1")
        self.assertEqual(calls[0]["kind"], "webhook")
        self.assertEqual(calls[0]["product_id"], "prod-1")
        self.assertEqual(calls[0]["payload"]["type"], "approval.decided")
        self.assertEqual(calls[0]["payload"]["data"]["amount"], 41200)
        self.assertEqual(fake.replies[0]["output"]["status"], "handled")

    def test_the_same_webhook_id_twice_gives_the_first_answer_and_one_delivery(self):
        calls = []
        fake = _FakeRelay([self._item("w1", "evt-1"), self._item("w2", "evt-1")])
        with tempfile.TemporaryDirectory() as folder:
            environ = dict(_keyed(), HARNESS_DATABASE_URL=os.path.join(folder, "h.sqlite"))
            run(environ, transport=fake, registry=self._registry(calls), rounds=2)
        self.assertEqual(len(calls), 1)
        self.assertEqual(fake.replies[0]["output"], fake.replies[1]["output"])
