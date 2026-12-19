"""Loopback HTTP. GET is unused. POST /health and POST /deliver are the routes.

The process prints BIND= and PORT= and refuses to start with a factory secret.
"""

import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn

from counter.env import assert_safe
from counter.kinds import route
from counter.pipeline import App, health_body
from counter.store import Store
from counter.world import WorldClient


class Service(ThreadingMixIn, HTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, bind, port, app, token):
        HTTPServer.__init__(self, (bind, port), Handler)
        self.app = app
        self.token = token


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_POST(self):
        raw = self.rfile.read(self._length())
        try:
            body = json.loads(raw.decode("utf-8")) if raw else {}
        except ValueError:
            self._send(400, {"status": "rejected", "summary": "bad json"})
            return
        if self.path == "/health":
            self._send(200, health_body())
            return
        if self.path == "/deliver":
            if not self._allowed():
                self._send(401, {"status": "rejected", "summary": "unauthorized"})
                return
            self._send(200, route(self.server.app, body))
            return
        self._send(404, {"status": "rejected", "summary": "unknown path"})

    def log_message(self, fmt, *args):
        return

    def _length(self):
        try:
            return int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return 0

    def _allowed(self):
        header = self.headers.get("Authorization", "")
        prefix = "Bearer "
        if not header.startswith(prefix):
            return False
        return header[len(prefix):] == self.server.token

    def _send(self, status, body):
        data = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def build_app(environ):
    """The world from WORLD_MCP_URL with the app token; state shared by every version."""
    url = environ.get("WORLD_MCP_URL", "")
    token = environ.get("APP_TOKEN", "")
    version = environ.get("POLICY_VERSION", "1")
    world = None
    if isinstance(url, str) and url.strip():
        world = WorldClient(url, token)
    folder = environ.get("APP_STATE_DIR", "")
    store = None
    if isinstance(folder, str) and folder.strip():
        os.makedirs(folder, exist_ok=True)
        store = Store(os.path.join(folder, "state.sqlite"))
    return App(world, store=store, policy_version=version or "1")


def serve(environ=None):
    """Bind loopback and print the port. Returns the server, still not looping."""
    env = os.environ if environ is None else environ
    assert_safe(env)
    bind = env.get("BIND", "127.0.0.1")
    port = int(env.get("PORT", "0"))
    server = Service(bind, port, build_app(env), env.get("APP_TOKEN"))
    return server


def main(environ=None):
    env = os.environ if environ is None else environ
    server = serve(env)
    bind, port = server.server_address
    print("BIND=%s" % bind, flush=True)
    print("PORT=%s" % port, flush=True)
    server.serve_forever()
