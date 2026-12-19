import os
import socket
import subprocess
import tempfile
import threading
import unittest
import urllib.request
from http.server import HTTPServer

from harness.front_door.serve import HealthHandler, ready


def _env(secret_path, public_url, listen):
    return {
        "HARNESS_LISTEN_ADDRESS": listen,
        "HARNESS_PUBLIC_BASE_URL": public_url,
        "HARNESS_REGISTRATION_SECRET_PATH": secret_path,
    }


class HealthReachTest(unittest.TestCase):
    def test_http_registration_url_exits_before_bind(self):
        path = self._secret("registration-secret")
        try:
            with self.assertRaises(SystemExit):
                ready(_env(path, "http://harness.example", "127.0.0.1:9"))
        finally:
            os.unlink(path)

    def test_health_reports_process_up(self):
        server = HTTPServer(("127.0.0.1", 0), HealthHandler)
        thread = threading.Thread(target=server.serve_forever)
        thread.daemon = True
        thread.start()
        try:
            port = server.server_address[1]
            response = urllib.request.urlopen("http://127.0.0.1:%s/health" % port, timeout=2)
            self.assertEqual(response.status, 200)
            self.assertEqual(response.read(), b"ok\n")
        finally:
            server.shutdown()
            thread.join(timeout=2)
            server.server_close()

    def test_smoke_script_reaches_local_health(self):
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()
        path = self._secret("registration-secret")
        env = os.environ.copy()
        env.update(_env(path, "https://harness.example", "127.0.0.1:%s" % port))
        env["SMOKE_ONCE"] = "1"
        root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
        try:
            completed = subprocess.run(
                [os.path.join(root, "scripts", "https-reach.sh"), str(port)],
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
        finally:
            os.unlink(path)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("ok", completed.stdout)
        self.assertIn("curl -fsS https://harness.example/health", completed.stdout)

    def _secret(self, value):
        handle = tempfile.NamedTemporaryFile(mode="w", delete=False)
        handle.write(value + "\n")
        handle.close()
        return handle.name


if __name__ == "__main__":
    unittest.main()
