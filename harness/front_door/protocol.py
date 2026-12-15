"""JSON-RPC methods for the factory tools. This module does not speak HTTP."""

PROTOCOL_VERSION = "2025-06-18"


class Reply(object):
    def __init__(self, status, payload=None, session_id=None):
        self.status = status
        self.payload = payload
        self.session_id = session_id


def _result(msg_id, result, session_id=None):
    return Reply(
        200,
        {"jsonrpc": "2.0", "id": msg_id, "result": result},
        session_id,
    )


def _error(msg_id, code, message, status=200):
    return Reply(
        status,
        {
            "jsonrpc": "2.0",
            "id": msg_id,
            "error": {"code": code, "message": message},
        },
    )


def dispatch(message, registry, server_info, sessions, session_header):
    """Run one JSON-RPC message. Tool handlers run only for tools/call."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return _error(None, -32600, "invalid request", 400)
    method = message.get("method")
    if not isinstance(method, str):
        return _error(message.get("id"), -32600, "invalid request", 400)
    if "id" not in message:
        return Reply(202)
    msg_id = message.get("id")
    if method == "initialize":
        session_id = sessions.issue()
        info = server_info or {"name": "", "version": ""}
        return _result(
            msg_id,
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": info.get("name", ""), "version": info.get("version", "")},
            },
            session_id,
        )
    if not sessions.allows(session_header):
        return _error(msg_id, -32001, "session not found", 404)
    if method == "tools/list":
        return _result(msg_id, {"tools": registry.list_tools()})
    if method == "tools/call":
        params = message.get("params") or {}
        name = params.get("name")
        outcome = registry.call(name, params.get("arguments"))
        if outcome is None:
            return _error(msg_id, -32602, "unknown tool")
        return _result(msg_id, outcome)
    return _error(msg_id, -32601, "method not found")
