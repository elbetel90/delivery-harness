"""Local HTTP front door. TLS stays in front of this process.

GET /health reports only that this process is up. The registered address is
the public https URL stored in configuration.
"""

import os
from http.server import BaseHTTPRequestHandler, HTTPServer

from harness.config import load_config, load_env_file, logger, read_registration_secret
from harness.front_door.streamable_http import MCP_PATH, StreamableHttpTransport
from harness.log import emit

_LOOPBACK = ("127.0.0.1", "localhost")


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path != "/health":
            self.send_response(404)
            self.end_headers()
            return
        body = b"ok\n"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        emit("info", event="health")

    def log_message(self, fmt, *args):
        return


def ready(environ):
    """Check the secret and the https registration URL before any socket is bound."""
    config = load_config(environ)
    config.registration_secret = read_registration_secret(config.registration_secret_path)
    if not config.registration_secret:
        logger.error("registration secret is missing or empty")
        raise SystemExit(1)
    if not config.public_base_url.startswith("https://"):
        logger.error("registered address must start with https://")
        raise SystemExit(1)
    host, separator, port_text = config.listen_address.rpartition(":")
    if separator != ":" or host not in _LOOPBACK:
        logger.error("listen address must be loopback; the public ingress is the https URL")
        raise SystemExit(1)
    try:
        port = int(port_text)
    except ValueError:
        logger.error("listen address must be host:port")
        raise SystemExit(1)
    return config, host, port


def front_door_handler(verifier=None, registry=None, server_info=None):
    """Loopback handler for /health and the MCP endpoint.

    verifier defaults to deny. Tests pass a fake verifier explicitly.
    """
    transport = StreamableHttpTransport(registry, verifier, server_info)

    class Handler(HealthHandler):
        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path == MCP_PATH:
                self._respond("GET")
                return
            HealthHandler.do_GET(self)

        def do_POST(self):
            self._respond("POST")

        def do_DELETE(self):
            self._respond("DELETE")

        def _respond(self, method):
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except (TypeError, ValueError):
                length = 0
            body = self.rfile.read(length) if length > 0 else b""
            status, headers, payload = transport.handle(method, self.path, self.headers, body)
            self.send_response(status)
            for key, value in headers:
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            if payload:
                self.wfile.write(payload)

    return Handler


def serve(environ=None):
    if environ is None:
        load_env_file()
        environ = os.environ
    config, host, port = ready(environ)
    handler = front_door_handler(
        server_info={"name": config.name, "version": config.version}
    )
    server = HTTPServer((host, port), handler)
    server.serve_forever()


if __name__ == "__main__":
    serve()
