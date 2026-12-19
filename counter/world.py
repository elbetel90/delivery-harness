"""Call the world only at the configured host.

Test mode is always on: a URL whose host is not WORLD_MCP_URL is refused
before any transport runs.
"""

import json
import threading
from urllib.parse import urlsplit

try:
    from urllib.request import Request, urlopen
    from urllib.error import HTTPError
except ImportError:
    from urllib2 import Request, urlopen, HTTPError


class WorldError(ValueError):
    """Refused before a socket was opened."""


class ToolError(Exception):
    """The world answered with an HTTP status the caller can retry or stop."""

    def __init__(self, status, body):
        Exception.__init__(self, body)
        self.status = status
        self.body = body


class WorldClient(object):
    def __init__(self, mcp_url, token, transport=None):
        if not isinstance(mcp_url, str) or not mcp_url.startswith("https://"):
            raise WorldError("mcp_url must start with https://")
        self.mcp_url = mcp_url
        self.token = token
        self.transport = transport if transport is not None else mcp_transport

    def call(self, name, arguments):
        return self.call_at(self.mcp_url, name, arguments)

    def call_at(self, url, name, arguments):
        assert_same_host(url, self.mcp_url)
        return self.transport(url, self.token, name, arguments if isinstance(arguments, dict) else {})


def assert_same_host(url, allowed):
    """Refuse any host that is not the configured world URL."""
    if not isinstance(url, str) or not isinstance(allowed, str):
        raise WorldError("host is not WORLD_MCP_URL")
    left = urlsplit(url)
    right = urlsplit(allowed)
    if left.scheme != right.scheme or left.netloc != right.netloc or left.scheme != "https":
        raise WorldError("host is not WORLD_MCP_URL")


PROTOCOL_VERSION = "2025-06-18"
_SESSIONS = {}
_LOCK = threading.Lock()


class _Session(object):
    """One MCP Streamable HTTP session: initialize once, then tools/call."""

    def __init__(self, url, token):
        self.url = url
        self.token = token
        self.session_id = None
        self.ready = False
        self.rpc_id = 0
        self.lock = threading.Lock()

    def post(self, message, timeout=30):
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": PROTOCOL_VERSION,
            "Authorization": "Bearer " + (self.token or ""),
        }
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        request = Request(self.url, data=json.dumps(message).encode("utf-8"), headers=headers)
        try:
            response = urlopen(request, timeout=timeout)
            status = response.getcode()
            raw = response.read()
            content_type = response.headers.get("Content-Type", "") or ""
            session_id = response.headers.get("Mcp-Session-Id")
        except HTTPError as exc:
            status = exc.code
            raw = b""
            content_type = ""
            session_id = None
        if session_id:
            self.session_id = session_id
        if status == 503:
            raise ToolError(503, "unavailable")
        if status >= 400:
            raise ToolError(status, "world call failed")
        return decode(raw, content_type)

    def ensure(self):
        with self.lock:
            if self.ready:
                return
            self.rpc_id += 1
            self.post({
                "jsonrpc": "2.0",
                "id": self.rpc_id,
                "method": "initialize",
                "params": {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "app", "version": "1"},
                },
            })
            self.post({"jsonrpc": "2.0", "method": "notifications/initialized"})
            self.ready = True

    def call(self, name, arguments):
        self.ensure()
        with self.lock:
            self.rpc_id += 1
            rpc_id = self.rpc_id
        return self.post({
            "jsonrpc": "2.0",
            "id": rpc_id,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        })


def decode(raw, content_type):
    """A JSON body, or the last data line of an event stream."""
    if not raw:
        return None
    text = raw.decode("utf-8")
    stripped = text.lstrip()
    if "text/event-stream" in content_type or stripped.startswith(("data:", "event:")):
        chunks = [line[5:].strip() for line in text.splitlines() if line.startswith("data:")]
        for chunk in reversed(chunks):
            if chunk and chunk != "[DONE]":
                return json.loads(chunk)
        return None
    return json.loads(text)


def tool_value(result):
    """structuredContent, else the first text part parsed as JSON."""
    if not isinstance(result, dict):
        return result
    structured = result.get("structuredContent")
    if isinstance(structured, dict):
        return structured
    content = result.get("content")
    if isinstance(content, list):
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text":
                text = part.get("text") or ""
                if text.strip() == "":
                    return None
                try:
                    return json.loads(text)
                except ValueError:
                    return {"text": text}
    return result


def _session(url, token):
    with _LOCK:
        found = _SESSIONS.get((url, token))
        if found is None:
            found = _Session(url, token)
            _SESSIONS[(url, token)] = found
        return found


def mcp_transport(url, token, name, arguments):
    """MCP tools/call over Streamable HTTP. The app token is the only credential."""
    session = _session(url, token)
    try:
        parsed = session.call(name, arguments)
    except ToolError as exc:
        if exc.status != 404:
            raise
        with _LOCK:
            _SESSIONS.pop((url, token), None)
        parsed = _session(url, token).call(name, arguments)
    if not isinstance(parsed, dict):
        raise ToolError(502, "world call failed")
    if parsed.get("error"):
        raise ToolError(400, "world call failed")
    result = parsed.get("result")
    raw = tool_value(result)
    log_shape(name, raw)
    value = unwrap(raw)
    if isinstance(result, dict) and result.get("isError") and not _is_refusal(value):
        value = refusal(value)
    return value


ENVELOPE_KEYS = frozenset(("ok", "data", "error", "grade"))


def is_envelope(value):
    """The real world wraps every result: {"ok", "data", "error", "grade"}."""
    return (
        isinstance(value, dict)
        and "ok" in value
        and ("data" in value or "error" in value)
        and set(value) <= ENVELOPE_KEYS
    )


def unwrap(value):
    """What a world call answered, with the envelope taken off.

    {"ok": true, "data": X} is X. {"ok": false, "error": ...} is a refusal, or a
    503 ToolError when the error is an outage. A bare failure body,
    {"error": "service_unavailable", "status": 503}, is read the same way. Any
    other value is returned unchanged, so calling this twice is harmless.
    """
    if is_envelope(value):
        if value.get("ok") is False or (value.get("ok") is not True and value.get("error")):
            return refusal(_error_fields(value.get("error")))
        data = value.get("data")
        return unwrap_call(data if data is not None else {})
    value = unwrap_call(value)
    if _is_error_body(value):
        return refusal(value)
    return value


CALL_KEYS = frozenset(("status", "replayed", "response", "tool"))


def is_call_record(value):
    """Inside the envelope the real world puts a call record (Halden run 3, 16 Dec):
    {"status": "ok" | "error", "replayed": bool, "tool": name, "response": result}."""
    return (
        isinstance(value, dict)
        and "response" in value
        and "status" in value
        and set(value) <= CALL_KEYS
    )


def unwrap_call(value):
    """The result from a call record. status "error" is a refusal, even though the
    envelope said ok true: {"status": "error", "response": {"error": "order_unknown"}}.
    An outage (service_unavailable, or a 5xx status) raises a 503 ToolError."""
    if not is_call_record(value):
        return value
    response = value.get("response")
    if str(value.get("status")).lower() == "ok":
        return response if response is not None else {}
    fields = dict(response) if isinstance(response, dict) else {"error": str(response or "refused")}
    if not fields.get("error") and not fields.get("code"):
        fields["error"] = "refused"
    return refusal(fields)


def _error_fields(error):
    if isinstance(error, dict):
        fields = dict(error)
        if not fields.get("code") and isinstance(fields.get("error"), str):
            fields["code"] = fields["error"]
        return fields
    if isinstance(error, str):
        return {"code": error}
    return {"code": "refused"}


def _is_refusal(value):
    return isinstance(value, dict) and value.get("refused") is True


def _is_error_body(value):
    """{"error": code, "status": n} with no other fields: a refusal or an outage."""
    if not isinstance(value, dict) or not isinstance(value.get("error"), str):
        return False
    if value.get("ok") is True:
        return False
    return isinstance(value.get("status"), int) or set(value) <= {"error", "message", "code"}


def log_shape(name, value):
    """One line per world call: the tool and the result's top-level keys, never values."""
    import sys

    if isinstance(value, dict):
        shape = ",".join(sorted(str(key) for key in value))
    else:
        shape = type(value).__name__
    sys.stderr.write(json.dumps({"event": "world_call", "tool": name, "keys": shape}) + "\n")
    sys.stderr.flush()


def refusal(value):
    """A tool that said no. 503-style codes raise; a business refusal is data."""
    code = None
    message = ""
    if isinstance(value, dict):
        code = value.get("code") or value.get("error")
        if isinstance(code, dict):
            value = _error_fields(code)
            code = value.get("code")
        message = value.get("message") or value.get("text") or ""
    status = value.get("status") if isinstance(value, dict) else None
    if isinstance(status, str) and status.isdigit():
        status = int(status)
    if code in ("unavailable", "service_unavailable", "http_503", "timeout", "internal_error") or (isinstance(status, int) and status >= 500):
        raise ToolError(503, "unavailable")
    return {"refused": True, "error": code or "refused", "message": message}
