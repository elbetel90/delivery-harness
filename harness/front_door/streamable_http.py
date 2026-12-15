"""Streamable HTTP transport. Tool handlers do not depend on this module.

POST /mcp carries one JSON-RPC message. A request is answered as JSON when
the client accepts application/json, and as one SSE event otherwise.
"""

import json
import uuid

from harness.front_door.auth import Check, deny
from harness.front_door.protocol import dispatch
from harness.front_door.registry import build_registry

MCP_PATH = "/mcp"


class Sessions(object):
    def __init__(self):
        self._ids = set()

    def issue(self):
        session_id = str(uuid.uuid4())
        self._ids.add(session_id)
        return session_id

    def allows(self, session_id):
        return bool(session_id) and session_id in self._ids

    def drop(self, session_id):
        self._ids.discard(session_id)


class StreamableHttpTransport(object):
    def __init__(self, registry=None, verifier=None, server_info=None):
        self.registry = registry if registry is not None else build_registry()
        self.verifier = verifier if verifier is not None else deny
        self.server_info = server_info or {"name": "", "version": ""}
        self.sessions = Sessions()

    def handle(self, method, path, headers, body):
        """Return status, header pairs, and a body. Denied calls never reach a tool."""
        if _path(path) != MCP_PATH:
            return 404, [], b""
        header_map = _header_map(headers)
        if method == "GET":
            return 405, [("Allow", "POST, DELETE")], b""
        if method == "DELETE":
            if not self.verifier(Check(header_map, body)):
                return _unauthorized(None)
            session_id = header_map.get("mcp-session-id")
            if not self.sessions.allows(session_id):
                return 404, [], b""
            self.sessions.drop(session_id)
            return 200, [], b""
        if method != "POST":
            return 405, [("Allow", "POST, DELETE")], b""
        if not _json_content(header_map.get("content-type", "")):
            return 415, [], b""
        if not self.verifier(Check(header_map, body)):
            return _unauthorized(_message_id(body))
        try:
            message = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeError):
            return _encode(_error_body(None, -32700, "parse error"), 400, header_map, None)
        if isinstance(message, list):
            return 400, [], b""
        reply = dispatch(
            message,
            self.registry,
            self.server_info,
            self.sessions,
            header_map.get("mcp-session-id"),
        )
        if reply.payload is None:
            return reply.status, [], b""
        if not _accepts_response(header_map.get("accept", "")):
            return 406, [], b""
        return _encode(reply.payload, reply.status, header_map, reply.session_id)


def _path(path):
    return path.split("?", 1)[0]


def _header_map(headers):
    found = {}
    for key in headers.keys():
        found[key.lower()] = headers.get(key)
    return found


def _accepts_response(accept):
    return "application/json" in accept or "text/event-stream" in accept


def _json_content(value):
    media = value.split(";", 1)[0].strip().lower()
    return media == "application/json"


def _message_id(body):
    try:
        message = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeError, AttributeError):
        return None
    if isinstance(message, dict) and "id" in message:
        return message.get("id")
    return None


def _unauthorized(msg_id):
    return _encode(_error_body(msg_id, -32001, "unauthorized"), 401, {}, None)


def _error_body(msg_id, code, message):
    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "error": {"code": code, "message": message},
    }


def _encode(payload, status, header_map, session_id):
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    accept = header_map.get("accept", "")
    headers = []
    if session_id:
        headers.append(("Mcp-Session-Id", session_id))
    if "application/json" in accept or "text/event-stream" not in accept:
        headers.append(("Content-Type", "application/json"))
        return status, headers, raw
    headers.append(("Content-Type", "text/event-stream"))
    framed = b"event: message\ndata: " + raw + b"\n\n"
    return status, headers, framed
