import json
import threading
import unittest
import urllib.error
import urllib.request
from http.server import HTTPServer

from harness.front_door.registry import build_registry
from harness.front_door.serve import front_door_handler

_ACCEPT = "application/json, text/event-stream"
_FACTORY_TOOLS = ["describe", "submit_order", "order_status", "deliver"]


def _tracking_registry():
    registry = build_registry()
    called = []
    for name, handler in list(registry.handlers.items()):

        def wrapped(arguments, name=name, handler=handler):
            called.append(name)
            return handler(arguments)

        registry.handlers[name] = wrapped
    return registry, called


def _post(url, payload, session=None):
    data = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json", "Accept": _ACCEPT}
    if session:
        headers["Mcp-Session-Id"] = session
    request = urllib.request.Request(url, data=data, headers=headers)
    try:
        response = urllib.request.urlopen(request, timeout=2)
        status = response.status
        body = response.read()
        session_id = response.headers.get("Mcp-Session-Id")
        response.close()
    except urllib.error.HTTPError as error:
        status = error.code
        body = error.read()
        session_id = error.headers.get("Mcp-Session-Id")
        error.close()
    parsed = json.loads(body.decode("utf-8")) if body else None
    return status, session_id, parsed


class McpFrontDoorTest(unittest.TestCase):
    def test_booted_server_lists_the_four_factory_tools(self):
        registry, _called = _tracking_registry()
        server = self._boot(lambda _check: True, registry)
        try:
            url = "http://127.0.0.1:%s/mcp" % server.server_address[1]
            status, session_id, opened = _post(
                url,
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-06-18",
                        "capabilities": {},
                        "clientInfo": {"name": "contract", "version": "0"},
                    },
                },
            )
            self.assertEqual(status, 200, opened)
            self.assertTrue(session_id)
            status, _session, listed = _post(
                url, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, session_id
            )
            self.assertEqual(status, 200, listed)
            tools = listed["result"]["tools"]
            names = [tool["name"] for tool in tools]
            self.assertEqual(names, _FACTORY_TOOLS)
            for tool in tools:
                self.assertNotIn("halden", json.dumps(tool).lower())
            by_name = {tool["name"]: tool["inputSchema"]["properties"] for tool in tools}
            self.assertEqual(sorted(by_name["describe"].keys()), [])
            self.assertEqual(
                sorted(by_name["submit_order"].keys()),
                [
                    "client_name",
                    "kind",
                    "model_gateway",
                    "order_id",
                    "product_id",
                    "request_text",
                    "run_id",
                    "virtual_now",
                    "world",
                ],
            )
            self.assertEqual(
                sorted(by_name["submit_order"]["world"]["properties"].keys()),
                ["app_token", "expires_at", "factory_token", "mcp_url"],
            )
            self.assertEqual(sorted(by_name["order_status"].keys()), ["order_id"])
            self.assertEqual(
                sorted(by_name["deliver"].keys()),
                ["kind", "payload", "product_id", "request_id", "virtual_now"],
            )
        finally:
            self._stop(server)

    def test_allowed_call_reaches_the_stub_and_denied_call_does_not(self):
        allowed, allowed_calls = _tracking_registry()
        denied, denied_calls = _tracking_registry()
        defaulted, default_calls = _tracking_registry()
        allowed_server = self._boot(lambda _check: True, allowed)
        denied_server = self._boot(lambda _check: False, denied)
        default_server = self._boot(None, defaulted)
        try:
            self._call_each(allowed_server)
            self.assertEqual(allowed_calls, _FACTORY_TOOLS)
            self._call_each(denied_server)
            self._call_each(default_server)
            self.assertEqual(denied_calls, [])
            self.assertEqual(default_calls, [])
        finally:
            self._stop(allowed_server)
            self._stop(denied_server)
            self._stop(default_server)

    def _call_each(self, server):
        url = "http://127.0.0.1:%s/mcp" % server.server_address[1]
        status, session_id, opened = _post(
            url,
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        )
        for index, name in enumerate(_FACTORY_TOOLS, start=2):
            call_status, _session, body = _post(
                url,
                {
                    "jsonrpc": "2.0",
                    "id": index,
                    "method": "tools/call",
                    "params": {"name": name, "arguments": {}},
                },
                session_id,
            )
            if status == 200:
                self.assertEqual(call_status, 200, body)
                text = body["result"]["content"][0]["text"]
                if name == "describe":
                    identity = json.loads(text)
                    self.assertEqual(identity["contract_version"], "1")
                    self.assertIsInstance(identity["contract_version"], str)
                    self.assertFalse(body["result"]["isError"])
                elif name == "submit_order":
                    refused = json.loads(text)
                    self.assertFalse(body["result"]["isError"])
                    self.assertIs(refused["accepted"], False)
                    self.assertIn("missing", refused["message"])
                elif name == "deliver":
                    refused = json.loads(text)
                    self.assertFalse(body["result"]["isError"])
                    self.assertEqual(refused["status"], "rejected")
                    self.assertIn("missing", refused["summary"])
                elif name == "order_status":
                    self.assertTrue(body["result"]["isError"])
                    self.assertIn("missing", text)
            else:
                self.assertEqual(call_status, 401, body)
                self.assertNotIn("not implemented", json.dumps(body))

    def _boot(self, verifier, registry):
        handler = front_door_handler(
            verifier=verifier,
            registry=registry,
            server_info={"name": "harness", "version": "0"},
        )
        server = HTTPServer(("127.0.0.1", 0), handler)
        thread = threading.Thread(target=server.serve_forever)
        thread.daemon = True
        thread.start()
        server._thread = thread
        return server

    def _stop(self, server):
        server.shutdown()
        server._thread.join(timeout=2)
        server.server_close()


if __name__ == "__main__":
    unittest.main()
