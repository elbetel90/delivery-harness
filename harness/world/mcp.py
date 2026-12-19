"""MCP Streamable HTTP client for world tools.

One session per world URL and token. The token goes only on the
Authorization header and is never logged. A tool error keeps its short
code, such as tool_not_allowed or phase_closed, and drops the body.
"""

import json
import threading
import urllib.error
import urllib.request

from harness.front_door.protocol import PROTOCOL_VERSION


class WorldToolError(ValueError):
    """The world refused a call. code is short; status is the HTTP status."""

    def __init__(self, code, status=None):
        ValueError.__init__(self, code)
        self.code = code
        self.status = status


class _RefuseRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise WorldToolError("redirect_refused", code)


class McpSession(object):
    """initialize once, then tools/call. Re-initializes once on HTTP 404."""

    def __init__(self, url, token, urlopen=None, timeout=60):
        self._url = url
        self._token = token
        self._urlopen = urlopen or urllib.request.build_opener(_RefuseRedirect).open
        self._timeout = timeout
        self._session_id = None
        self._ready = False
        self._rpc_id = 0
        self._lock = threading.Lock()

    def call_tool(self, name, arguments):
        try:
            return self._call(name, arguments)
        except WorldToolError as exc:
            if exc.status != 404:
                raise
            with self._lock:
                self._ready = False
                self._session_id = None
            return self._call(name, arguments)

    def list_tools(self):
        self._ensure()
        payload = self._post({"jsonrpc": "2.0", "id": self._next_id(), "method": "tools/list"})
        if not isinstance(payload, dict) or payload.get("error"):
            raise WorldToolError("tools_list_failed")
        result = payload.get("result") or {}
        return result.get("tools") or []

    def _call(self, name, arguments):
        self._ensure()
        payload = self._post(
            {
                "jsonrpc": "2.0",
                "id": self._next_id(),
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments or {}},
            }
        )
        if not isinstance(payload, dict):
            raise WorldToolError("empty_response")
        if payload.get("error"):
            raise WorldToolError(_error_code(payload["error"]))
        return tool_result(payload.get("result"))

    def _ensure(self):
        with self._lock:
            if self._ready:
                return
            self._post(
                {
                    "jsonrpc": "2.0",
                    "id": self._next_id(),
                    "method": "initialize",
                    "params": {
                        "protocolVersion": PROTOCOL_VERSION,
                        "capabilities": {},
                        "clientInfo": {"name": "delivery-harness", "version": "1"},
                    },
                }
            )
            self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
            self._ready = True

    def _next_id(self):
        self._rpc_id += 1
        return self._rpc_id

    def _post(self, message):
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": PROTOCOL_VERSION,
            "Authorization": "Bearer " + (self._token or ""),
        }
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        data = json.dumps(message).encode("utf-8")
        request = urllib.request.Request(self._url, data=data, headers=headers)
        try:
            response = self._urlopen(request, timeout=self._timeout)
        except urllib.error.HTTPError as exc:
            exc.close()
            raise WorldToolError("http_%s" % exc.code, exc.code)
        except urllib.error.URLError:
            raise WorldToolError("unreachable")
        try:
            raw = response.read()
            content_type = response.headers.get("Content-Type", "") or ""
            session_id = response.headers.get("Mcp-Session-Id")
        finally:
            response.close()
        if session_id:
            self._session_id = session_id
        return decode_message(raw, content_type)


def decode_message(raw, content_type):
    """JSON body, or the last data line of an event stream."""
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


def tool_result(result):
    """structuredContent, else the first text part as JSON. isError raises its code."""
    if not isinstance(result, dict):
        return result
    text = _first_text(result)
    if result.get("isError"):
        raise WorldToolError(_text_code(text))
    structured = result.get("structuredContent")
    if isinstance(structured, dict):
        return unwrap(structured)
    if text is None:
        return result
    if text.strip() == "":
        return None
    try:
        parsed = json.loads(text)
    except ValueError:
        return {"text": text}
    return unwrap(parsed)


_ENVELOPE = {"ok", "data", "error", "grade"}


def unwrap(value):
    """The real factory tools answer {"ok", "data", "error", "grade"}: return data.

    ok false raises the error's code. Service results such as
    {"ok": true, "reply_no": 1} have no data key and pass through.
    """
    if isinstance(value, dict) and isinstance(value.get("error"), str) and value.get("ok") is not True \
            and isinstance(value.get("status"), int) and value["status"] >= 400:
        # A refusal or outage printed as an ordinary result: {"error": code, "status": n}.
        raise WorldToolError(value["error"][:64], value["status"])
    if not isinstance(value, dict) or "data" not in value or "ok" not in value:
        return value
    if not set(value) <= _ENVELOPE:
        return value
    if value.get("ok") is False:
        error = value.get("error")
        if isinstance(error, dict):
            error = error.get("code") or error.get("message")
        raise WorldToolError(str(error or "tool_error")[:64])
    return value.get("data")


def _first_text(result):
    content = result.get("content")
    if isinstance(content, list):
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text":
                return part.get("text") or ""
    return None


def _text_code(text):
    if not text:
        return "tool_error"
    try:
        parsed = json.loads(text)
    except ValueError:
        return text.strip().split()[0].strip(":,.")[:64] if text.strip() else "tool_error"
    if isinstance(parsed, dict):
        for key in ("code", "error"):
            value = parsed.get(key)
            if isinstance(value, str) and value:
                return value[:64]
            if isinstance(value, dict) and isinstance(value.get("code"), str):
                return value["code"][:64]
    return "tool_error"


def _error_code(error):
    if isinstance(error, dict):
        data = error.get("data")
        if isinstance(data, dict) and isinstance(data.get("code"), str):
            return data["code"][:64]
        message = error.get("message")
        if isinstance(message, str) and message:
            return message.split()[0][:64]
    return "rpc_error"


class SessionPool(object):
    """One session per (url, token). Safe to share between threads."""

    def __init__(self, urlopen=None):
        self._urlopen = urlopen
        self._sessions = {}
        self._lock = threading.Lock()

    def session(self, url, token):
        key = (url, token)
        with self._lock:
            found = self._sessions.get(key)
            if found is None:
                found = McpSession(url, token, urlopen=self._urlopen)
                self._sessions[key] = found
            return found

    def transport(self, url, token, tool, arguments):
        """The callable WorldClient takes as its transport."""
        return self.session(url, token).call_tool(tool, arguments)
