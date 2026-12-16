"""Outbound Sim Hours relay client.

The process connects to the relay and does not listen. Nothing on that
connection is Standard-Webhooks signed. A repeated webhook id is answered
with the first result and does not run the tool again.
"""

import json
import sqlite3
import logging
import os
import sys
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from harness.config import load_config, load_env_file
from harness.front_door.deliver import product_for_webhook
from harness.front_door.protocol import PROTOCOL_VERSION
from harness.front_door.registry import build_registry
from harness.log import configure_logging, emit
from harness.migrate import apply, connect

logger = logging.getLogger("harness.relay")

RELAY_KEY = "SIMHOURS_RELAY_KEY"
RELAY_URL = "HARNESS_RELAY_URL"
DEFAULT_WAIT_S = 20
MAX_WAIT_S = 25
MAX_OUTPUT_BYTES = 64 * 1024
CONCURRENT = 8


class RelayCallError(Exception):
    """A relay tool call failed. The message is a short code, not a body."""


class _RefuseRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise RelayCallError("redirect_refused")


def _default_open():
    return _KeepAliveOpen()


def _peer_closed(sock):
    """True when the server has closed this idle connection (it is readable with
    nothing asked: an end of file or a stray byte)."""
    if sock is None:
        return False
    import select

    try:
        readable, _w, _x = select.select([sock], [], [], 0)
    except (OSError, ValueError):
        return True
    return bool(readable)


class _KeepAliveResponse(object):
    def __init__(self, status, headers, body):
        self.status = status
        self.headers = headers
        self._body = body

    def read(self):
        return self._body

    def close(self):
        return None


class _KeepAliveOpen(object):
    """POST over one kept-open HTTPS connection. A fresh TCP and TLS handshake to
    Sim Hours costs about half a second, and each relay item needs an ack and a
    reply. Redirects are refused, as before. A connection the server dropped is
    reopened once, only when the request never got an answer."""

    # A connection idle longer than this is not reused. A network path can drop
    # an idle connection without telling either end; a request on it then waits
    # its whole timeout. A fresh TLS connection costs about 0.7 s; the MCP
    # session id is kept, so no new initialize is needed.
    MAX_IDLE_S = 15.0

    def __init__(self):
        self._connection = None
        self._where = None
        self._last_used = 0.0

    def __call__(self, request, timeout=None):
        import http.client
        import io
        import socket
        import ssl
        import urllib.error
        from urllib.parse import urlsplit

        parts = urlsplit(request.full_url)
        where = (parts.hostname, parts.port or 443)
        path = parts.path or "/"
        if parts.query:
            path += "?" + parts.query
        headers = dict(request.header_items())
        headers.setdefault("Connection", "keep-alive")
        for attempt in (0, 1):
            if self._connection is not None and (
                    _peer_closed(self._connection.sock)
                    or time.monotonic() - self._last_used > self.MAX_IDLE_S):
                # Sim Hours closes an idle connection. Reopen now rather than
                # spend a round trip finding out.
                self._close()
            if self._connection is None or self._where != where:
                self._close()
                self._connection = http.client.HTTPSConnection(
                    where[0], where[1], timeout=timeout, context=ssl.create_default_context())
                self._where = where
            reused = self._connection.sock is not None
            if self._connection.sock is not None:
                self._connection.sock.settimeout(timeout)
            else:
                self._connection.timeout = timeout
            try:
                self._connection.request("POST", path, body=request.data, headers=headers)
                response = self._connection.getresponse()
                body = response.read()
            except socket.timeout:
                self._close()
                raise
            except (http.client.RemoteDisconnected, http.client.BadStatusLine, ConnectionError,
                    ssl.SSLError, OSError) as exc:
                self._close()
                if attempt == 0 and reused:
                    continue
                raise urllib.error.URLError(exc)
            except Exception:
                self._close()
                raise
            self._last_used = time.monotonic()
            if response.getheader("Connection", "").lower() == "close":
                self._close()
            if 300 <= response.status < 400:
                raise urllib.error.HTTPError(request.full_url, response.status, "redirect refused",
                                             response.headers, io.BytesIO(body))
            if response.status >= 400:
                raise urllib.error.HTTPError(request.full_url, response.status, response.reason,
                                             response.headers, io.BytesIO(body))
            return _KeepAliveResponse(response.status, response.headers, body)

    def _close(self):
        if self._connection is not None:
            try:
                self._connection.close()
            except Exception:
                pass
        self._connection = None


def _clamp_wait(wait_s):
    try:
        value = int(wait_s)
    except (TypeError, ValueError):
        return DEFAULT_WAIT_S
    if value < 0:
        return 0
    if value > MAX_WAIT_S:
        return MAX_WAIT_S
    return value


def _text(value):
    if isinstance(value, str) and value.strip() != "":
        return value
    return None


def _webhook_id(item):
    for key in ("webhook_id", "webhook-id"):
        found = _text(item.get(key))
        if found:
            return found
    return None


_CONTAINERS = (
    "call",
    "params",
    "request",
    "body",
    "message",
    "data",
    "payload",
    "input",
    "jsonrpc",
    "rpc",
    "tool_call",
    "invocation",
)
_NAME_KEYS = ("name", "tool", "tool_name", "toolName")
_ARGUMENT_KEYS = ("arguments", "args", "input", "parameters")
_FIELD_KEYS = (
    "order_id",
    "run_id",
    "client_name",
    "request_text",
    "world",
    "virtual_now",
    "product_id",
    "model_gateway",
    "request_id",
)
_INBOX_KINDS = ("call", "health", "webhook", "probe")


def _sources(item):
    found = []
    pending = [(item, 0)]
    while pending:
        current, depth = pending.pop(0)
        parsed = current if isinstance(current, dict) else _object_value(current)
        if not isinstance(parsed, dict):
            continue
        if any(parsed is previous for previous in found):
            continue
        found.append(parsed)
        if depth >= 4:
            continue
        for key in _CONTAINERS:
            child = parsed.get(key)
            if isinstance(child, dict) or isinstance(child, str):
                pending.append((child, depth + 1))
    return found


def _object_value(value):
    if isinstance(value, dict):
        return value
    if not isinstance(value, str) or value.strip() == "":
        return None
    try:
        parsed = json.loads(value)
    except ValueError:
        return None
    if isinstance(parsed, dict):
        return parsed
    return None


def _field_score(value):
    if not isinstance(value, dict):
        return -1
    return sum(1 for key in _FIELD_KEYS if key in value)


def _picked_fields(source):
    picked = {}
    for key in _FIELD_KEYS:
        if key in source:
            picked[key] = source[key]
    kind = source.get("kind")
    if isinstance(kind, str) and kind not in _INBOX_KINDS:
        picked["kind"] = kind
    if "kind" not in picked:
        for key in ("order_kind", "delivery_kind"):
            found = _text(source.get(key))
            if found:
                picked["kind"] = found
                break
    return picked


def _key_paths(value, prefix, depth, found):
    parsed = value if isinstance(value, dict) else _object_value(value)
    if not isinstance(parsed, dict) or depth > 3:
        return
    for key in sorted(parsed.keys()):
        path = key if prefix == "" else prefix + "." + key
        found.append(path)
        child = parsed.get(key)
        if isinstance(child, dict) or (isinstance(child, str) and child[:1] == "{"):
            _key_paths(child, path, depth + 1, found)


def _target(item):
    sources = _sources(item)
    name = ""
    for source in sources:
        for key in _NAME_KEYS:
            found = _text(source.get(key))
            if found and found not in _INBOX_KINDS:
                name = found
                break
        if name:
            break
    best = {}
    best_score = 0
    for source in sources:
        candidates = []
        for key in _ARGUMENT_KEYS:
            parsed = _object_value(source.get(key))
            if parsed is not None:
                candidates.append(parsed)
        if _field_score(source) > 0:
            candidates.append(_picked_fields(source))
        for candidate in candidates:
            score = _field_score(candidate)
            if score > best_score:
                best = candidate
                best_score = score
    if name != "describe" and name and best_score <= 0 and isinstance(item, dict):
        paths = []
        _key_paths(item, "", 0, paths)
        logger.error("relay call %s keys %s", name, ",".join(paths))
    return name, best


def _contains_nul(value):
    if isinstance(value, str):
        return "\x00" in value
    if isinstance(value, dict):
        for key, item in value.items():
            if _contains_nul(key) or _contains_nul(item):
                return True
        return False
    if isinstance(value, list):
        for item in value:
            if _contains_nul(item):
                return True
    return False


def _output_problem(output):
    if _contains_nul(output):
        return "invalid_output"
    encoded = json.dumps(output, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if len(encoded) > MAX_OUTPUT_BYTES:
        return "output_too_large"
    return None


def _envelope(item):
    """The world event inside a relay webhook item: a dict with type and data."""
    for source in _sources(item):
        if isinstance(source.get("type"), str) and "data" in source:
            return source
    return None


def _forward_webhook(item, registry):
    """Send a world event to the live app as one delivery keyed by webhook id."""
    envelope = _envelope(item)
    webhook_id = _webhook_id(item) or _text(item.get("message_id"))
    if envelope is None or not webhook_id:
        return {"accepted": True}, None
    product_id = product_for_webhook(
        _first_field(item, "product_id"), _first_field(item, "run_id")
    )
    if not product_id:
        return {"accepted": True, "status": "rejected", "summary": "no live product"}, None
    virtual_now = (
        _first_field(item, "virtual_now")
        or _text(envelope.get("timestamp"))
        or "1970-01-01T00:00:00Z"
    )
    arguments = {
        "product_id": product_id,
        "request_id": "webhook:" + webhook_id,
        "kind": "webhook",
        "virtual_now": virtual_now,
        "payload": {
            "type": envelope.get("type"),
            "timestamp": envelope.get("timestamp"),
            "data": envelope.get("data"),
        },
    }
    outcome = registry.call("deliver", arguments)
    if outcome is None:
        return None, {"code": "unknown_tool"}
    try:
        body = json.loads(outcome["content"][0]["text"])
    except (KeyError, IndexError, TypeError, ValueError):
        return None, {"code": "invalid_output"}
    if not isinstance(body, dict):
        return None, {"code": "invalid_output"}
    reply = {"accepted": True}
    for key in ("status", "summary", "served_by_version"):
        if body.get(key) is not None:
            reply[key] = body[key]
    return reply, None


def _first_field(item, name):
    for source in _sources(item):
        found = _text(source.get(name))
        if found:
            return found
    return None


def _invoke(item, registry):
    kind = item.get("kind")
    if kind == "webhook":
        return _forward_webhook(item, registry)
    if kind == "probe":
        return {"accepted": True}, None
    if kind == "health":
        name, arguments = "describe", {}
    elif kind == "call":
        name, arguments = _target(item)
    else:
        return None, {"code": "unknown_kind"}
    if not name:
        return None, {"code": "unknown_tool"}
    try:
        outcome = registry.call(name, arguments)
    except Exception:
        logger.exception("relay tool failed")
        return None, {"code": "failed"}
    if outcome is None:
        return None, {"code": "unknown_tool"}
    if outcome.get("isError"):
        return None, {"code": "rejected"}
    try:
        output = json.loads(outcome["content"][0]["text"])
    except (KeyError, IndexError, TypeError, ValueError):
        return None, {"code": "invalid_output"}
    if not isinstance(output, dict):
        return None, {"code": "invalid_output"}
    problem = _output_problem(output)
    if problem:
        return None, {"code": problem}
    return output, None


def _dispatch(item, transport, registry, memory, strict):
    message_id = _text(item.get("message_id")) if isinstance(item, dict) else None
    if message_id is None:
        logger.error("relay item has no message_id")
        return
    kind = item.get("kind") if isinstance(item.get("kind"), str) else ""
    emit("info", event="relay_item", message_id=message_id, kind=kind)
    try:
        acked = transport.inbox_ack(message_id)
    except Exception as exc:
        logger.error("relay ack failed: %s", type(exc).__name__)
        if strict:
            raise
        return
    if not isinstance(acked, dict) or acked.get("acked") is not True:
        return
    webhook_id = _webhook_id(item)
    if webhook_id and webhook_id in memory:
        output, error = memory[webhook_id]
    else:
        output, error = _invoke(item, registry)
        if webhook_id:
            memory[webhook_id] = (output, error)
    try:
        if error is not None:
            transport.reply(message_id, error=error)
        else:
            transport.reply(message_id, output=output)
    except Exception as exc:
        logger.error("relay reply failed: %s", type(exc).__name__)
        if strict:
            raise


def _dispatch_safely(item, transport, registry, memory):
    """Pool entry point. An unexpected error still answers the item."""
    try:
        _dispatch(item, transport, registry, memory, False)
    except Exception as exc:
        logger.error("relay item failed: %s", type(exc).__name__)
        message_id = _text(item.get("message_id")) if isinstance(item, dict) else None
        if message_id:
            try:
                transport.reply(message_id, error={"code": "failed"})
            except Exception:
                logger.error("relay reply failed")


def _open_transport(environ, key):
    url = (environ.get(RELAY_URL) or "").strip()
    if not url.startswith("https://"):
        logger.error("relay url is missing or not https")
        raise SystemExit(1)
    config = load_config(environ)
    return HttpRelayTransport(
        url,
        key,
        client_name=config.name,
        client_version=config.version,
    )


def run(environ=None, transport=None, registry=None, rounds=None):
    """Poll the relay. A missing key exits before any network call or listen."""
    if environ is None:
        environ = os.environ
    key = (environ.get(RELAY_KEY) or "").strip()
    if not key:
        logger.error("relay key is missing or empty")
        raise SystemExit(1)
    replies = None
    if transport is None:
        transport = _open_transport(environ, key)
        # One sender for every ack and reply: one warm connection and one MCP
        # session. A sender per thread paid a TLS handshake and an initialize
        # for each new thread, and Python 3.7 starts a new thread for each of the
        # first CONCURRENT items: health checks missed their deadline.
        replies = _LockedTransport(_open_transport(environ, key))
        replies.warm()
    if registry is None:
        registry = build_registry()
    memory = AnswerMemory(load_config(environ).database_url)
    served = 0
    strict = rounds is not None
    pool = None
    if not strict and replies is not None:
        pool = ThreadPoolExecutor(max_workers=CONCURRENT)
    logger.info("relay client starting")
    while rounds is None or served < rounds:
        try:
            item = transport.inbox_next(DEFAULT_WAIT_S)
        except Exception as exc:
            logger.error("relay poll failed: %s", type(exc).__name__)
            if strict:
                raise
            time.sleep(1)
            continue
        if not item:
            if strict:
                return served
            continue
        if pool is not None:
            pool.submit(_dispatch_safely, item, replies, registry, memory)
        else:
            _dispatch(item, transport, registry, memory, strict)
        served += 1
    return served


class _LockedTransport(object):
    """Ack and reply from worker threads share one session, one call at a time."""

    def __init__(self, inner):
        self._inner = inner
        self._lock = threading.Lock()

    def inbox_ack(self, message_id):
        with self._lock:
            return self._inner.inbox_ack(message_id)

    def reply(self, message_id, output=None, error=None):
        with self._lock:
            return self._inner.reply(message_id, output=output, error=error)

    def warm(self):
        """Open the session before the first item, so its ack is one round trip."""
        ensure = getattr(self._inner, "_ensure", None)
        if ensure is None:
            return
        with self._lock:
            try:
                ensure()
            except Exception as exc:
                logger.error("relay session warm-up failed: %s", type(exc).__name__)


class AnswerMemory(object):
    """First answer per webhook id. Stored in the database when one is configured."""

    def __init__(self, database=None):
        self._local = {}
        self._lock = threading.Lock()
        self._database = database or None
        self._ready = False

    def _open(self):
        connection = connect(self._database)
        if not self._ready:
            apply(connection)
            self._ready = True
        return connection

    def __contains__(self, webhook_id):
        return self._load(webhook_id) is not None

    def __getitem__(self, webhook_id):
        found = self._load(webhook_id)
        if found is None:
            raise KeyError(webhook_id)
        return found

    def __setitem__(self, webhook_id, answer):
        with self._lock:
            self._local[webhook_id] = answer
        if not self._database:
            return
        output, error = answer
        try:
            connection = self._open()
        except sqlite3.Error as exc:
            logger.error("relay answer not stored: %s", type(exc).__name__)
            return
        try:
            connection.execute(
                "INSERT OR IGNORE INTO relay_answers "
                "(webhook_id, kind, output, error, answered_at) VALUES (?, ?, ?, ?, ?)",
                (
                    webhook_id,
                    None,
                    None if output is None else json.dumps(output, sort_keys=True),
                    None if error is None else json.dumps(error, sort_keys=True),
                    time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                ),
            )
            connection.commit()
        except sqlite3.Error as exc:
            logger.error("relay answer not stored: %s", type(exc).__name__)
        finally:
            connection.close()

    def _load(self, webhook_id):
        with self._lock:
            if webhook_id in self._local:
                return self._local[webhook_id]
        if not self._database:
            return None
        try:
            connection = self._open()
        except sqlite3.Error as exc:
            logger.error("relay answers not read: %s %s", type(exc).__name__, exc)
            return None
        try:
            row = connection.execute(
                "SELECT output, error FROM relay_answers WHERE webhook_id = ?",
                (webhook_id,),
            ).fetchone()
        except sqlite3.Error as exc:
            logger.error("relay answers not read: %s %s", type(exc).__name__, exc)
            row = None
        finally:
            connection.close()
        if row is None:
            return None
        answer = (
            None if row["output"] is None else json.loads(row["output"]),
            None if row["error"] is None else json.loads(row["error"]),
        )
        with self._lock:
            self._local[webhook_id] = answer
        return answer


class HttpRelayTransport(object):
    """MCP Streamable HTTP client for the relay tools. The key is not logged."""

    def __init__(self, url, key, urlopen=None, client_name="", client_version=""):
        self._url = url
        self._key = key
        self._urlopen = urlopen or _default_open()
        self._client_name = client_name
        self._client_version = client_version
        self._session_id = None
        self._rpc_id = 0
        self._ready = False

    def inbox_next(self, wait_s):
        wait = _clamp_wait(wait_s)
        body = self._call_tool(
            "endpoint_inbox_next", {"wait_s": wait}, wait + 15
        )
        if not isinstance(body, dict):
            return None
        item = body.get("item")
        if item is None:
            return None
        if not isinstance(item, dict):
            raise RelayCallError("invalid_item")
        return item

    def inbox_ack(self, message_id):
        body = self._call_tool(
            "endpoint_inbox_ack", {"message_id": message_id}, 30
        )
        if not isinstance(body, dict):
            return {"acked": False}
        return body

    def reply(self, message_id, output=None, error=None):
        arguments = {"message_id": message_id}
        if error is not None:
            arguments["error"] = error
        else:
            arguments["output"] = output
        body = self._call_tool("endpoint_reply", arguments, 30)
        if not isinstance(body, dict):
            return {"status": "unknown"}
        return body

    def _call_tool(self, name, arguments, timeout):
        self._ensure()
        payload = self._post(
            {
                "jsonrpc": "2.0",
                "id": self._next_id(),
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            },
            timeout,
        )
        if not isinstance(payload, dict) or payload.get("error"):
            raise RelayCallError("tool_call_failed")
        return _tool_result(payload.get("result"))

    def _ensure(self):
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
                    "clientInfo": {
                        "name": self._client_name or "delivery-harness",
                        "version": self._client_version or "0",
                    },
                },
            },
            30,
        )
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"}, 30)
        self._ready = True

    def _next_id(self):
        self._rpc_id += 1
        return self._rpc_id

    def _authorization(self):
        return " ".join(("Bearer", self._key))

    def _request(self, message):
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": PROTOCOL_VERSION,
            "Authorization": self._authorization(),
        }
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        data = json.dumps(message).encode("utf-8")
        return urllib.request.Request(self._url, data=data, headers=headers)

    def _post(self, message, timeout):
        response = self._urlopen(self._request(message), timeout=timeout)
        try:
            raw = response.read()
            content_type = ""
            session_id = None
            headers = getattr(response, "headers", None)
            if headers is not None:
                content_type = headers.get("Content-Type", "") or ""
                session_id = headers.get("Mcp-Session-Id")
        finally:
            close = getattr(response, "close", None)
            if close is not None:
                close()
        if session_id:
            self._session_id = session_id
        return _decode_message(raw, content_type)


def _decode_message(raw, content_type):
    if not raw:
        return None
    text = raw.decode("utf-8")
    stripped = text.lstrip()
    if "text/event-stream" in content_type or stripped.startswith("data:") or stripped.startswith("event:"):
        chunks = []
        for line in text.splitlines():
            if line.startswith("data:"):
                chunks.append(line[5:].strip())
        for chunk in reversed(chunks):
            if chunk and chunk != "[DONE]":
                return json.loads(chunk)
        return None
    return json.loads(text)


def _tool_result(result):
    if not isinstance(result, dict):
        return None
    if result.get("isError"):
        raise RelayCallError("tool_error")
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
                return json.loads(text)
    return result


def main(argv=None):
    load_env_file()
    configure_logging()
    try:
        run()
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
