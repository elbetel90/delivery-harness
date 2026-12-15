"""Local HTTP front door. TLS stays in front of this process.

GET /health reports only that this process is up. The registered address is
the public https URL stored in configuration.
"""

import os
from http.server import BaseHTTPRequestHandler, HTTPServer

from harness.config import load_config, logger, read_registration_secret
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


def serve(environ=None):
    if environ is None:
        environ = os.environ
    _config, host, port = ready(environ)
    server = HTTPServer((host, port), HealthHandler)
    server.serve_forever()


if __name__ == "__main__":
    serve()
