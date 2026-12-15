"""Call the world only at the configured host.

Test mode is always on: a URL whose host is not WORLD_MCP_URL is refused
before any transport runs.
"""

import json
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


def mcp_transport(url, token, name, arguments):
    """JSON-RPC tools/call. The app token is the only credential attached."""
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    }
    data = json.dumps(payload).encode("utf-8")
    header = "Bearer " + token
    request = Request(url, data=data, headers={
        "Content-Type": "application/json",
        "Authorization": header,
    })
    try:
        response = urlopen(request, timeout=30)
        status = response.getcode()
        raw = response.read()
    except HTTPError as exc:
        status = exc.code
        raw = exc.read()
    if status == 503:
        raise ToolError(503, "unavailable")
    if status >= 400:
        raise ToolError(status, "world call failed")
    parsed = json.loads(raw.decode("utf-8"))
    if not isinstance(parsed, dict):
        raise ToolError(502, "world call failed")
    if parsed.get("error"):
        raise ToolError(400, "world call failed")
    result = parsed.get("result")
    if isinstance(result, dict) and result.get("isError"):
        raise ToolError(400, "world call failed")
    return result
