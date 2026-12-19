import logging
import os
import shutil
import socket
import subprocess
import tempfile
import unittest

from harness.config import load_env_file
from harness.front_door import relay
from harness.front_door import serve as serve_mod


class EnvFileTest(unittest.TestCase):
    def test_fills_unset_keeps_existing_and_ignores_a_missing_file(self):
        handle = tempfile.NamedTemporaryFile(mode="w", delete=False)
        handle.write(
            "\n".join(
                [
                    "",
                    "# comment",
                    "SIMHOURS_RELAY_KEY=from-file",
                    "HARNESS_NAME=from-file",
                    'HARNESS_RELAY_URL="https://simhours.example/api/mcp/relay"',
                    "export HARNESS_VERSION='0.0.0'",
                    "HARNESS_MODELS=tier_1, tier_3",
                    "not a pair",
                    "1BAD=nope",
                ]
            )
            + "\n"
        )
        handle.close()
        environ = {"HARNESS_NAME": "already", "HARNESS_DATABASE_URL": ""}
        records = []

        class Capture(logging.Handler):
            def emit(self, record):
                records.append(record.getMessage())

        handler = Capture()
        logger = logging.getLogger("harness.config")
        logger.addHandler(handler)
        try:
            load_env_file(handle.name, environ)
            load_env_file(handle.name + ".missing", environ)
        finally:
            logger.removeHandler(handler)
            os.unlink(handle.name)
        self.assertEqual(environ["SIMHOURS_RELAY_KEY"], "from-file")
        self.assertEqual(environ["HARNESS_NAME"], "already")
        self.assertEqual(environ["HARNESS_DATABASE_URL"], "")
        self.assertEqual(
            environ["HARNESS_RELAY_URL"], "https://simhours.example/api/mcp/relay"
        )
        self.assertEqual(environ["HARNESS_VERSION"], "0.0.0")
        self.assertEqual(environ["HARNESS_MODELS"], "tier_1, tier_3")
        self.assertNotIn("1BAD", environ)
        self.assertEqual(records, [])
        self.assertNotIn("from-file", "\n".join(records))

    def test_dict_target_does_not_change_process_environment(self):
        probe = "HARNESS_ENVFILE_PROBE"
        previous = os.environ.pop(probe, None)
        handle = tempfile.NamedTemporaryFile(mode="w", delete=False)
        handle.write(probe + "=from-file\n")
        handle.close()
        try:
            load_env_file(handle.name, {})
            self.assertNotIn(probe, os.environ)
        finally:
            os.unlink(handle.name)
            if previous is not None:
                os.environ[probe] = previous

    def test_relay_main_loads_cwd_file_before_run(self):
        probe = "HARNESS_ENVFILE_PROBE"
        previous = os.environ.pop(probe, None)
        directory = tempfile.mkdtemp()
        cwd = os.getcwd()
        calls = []

        def fake_run(*args, **kwargs):
            calls.append(os.environ.get(probe))

        original = relay.run
        relay.run = fake_run
        try:
            with open(os.path.join(directory, ".env"), "w") as handle:
                handle.write(probe + "=from-file\n")
            os.chdir(directory)
            relay.main()
            self.assertEqual(calls, ["from-file"])
        finally:
            relay.run = original
            os.chdir(cwd)
            os.environ.pop(probe, None)
            if previous is not None:
                os.environ[probe] = previous
            shutil.rmtree(directory)

    def test_serve_loads_only_when_environ_is_omitted(self):
        loaded = []
        original_load = serve_mod.load_env_file
        original_ready = serve_mod.ready

        def fake_load(path=None, environ=None):
            loaded.append(True)

        def fake_ready(environ):
            self.assertIs(environ, os.environ)
            raise SystemExit(7)

        serve_mod.load_env_file = fake_load
        serve_mod.ready = fake_ready
        try:
            with self.assertRaises(SystemExit):
                serve_mod.serve()
            self.assertEqual(loaded, [True])
            loaded[:] = []
            explicit = {"HARNESS_NAME": "passed"}

            def ready_explicit(environ):
                self.assertIs(environ, explicit)
                raise SystemExit(7)

            serve_mod.ready = ready_explicit
            with self.assertRaises(SystemExit):
                serve_mod.serve(explicit)
            self.assertEqual(loaded, [])
        finally:
            serve_mod.load_env_file = original_load
            serve_mod.ready = original_ready

    def test_reach_script_fills_unset_names_and_keeps_the_shell(self):
        root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
        env_path = os.path.join(root, ".env")
        if os.path.exists(env_path):
            self.skipTest(".env already present")
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()
        secret = tempfile.NamedTemporaryFile(mode="w", delete=False)
        secret.write("registration-secret\n")
        secret.close()
        env = os.environ.copy()
        env.pop("HARNESS_PUBLIC_BASE_URL", None)
        env.pop("HARNESS_REGISTRATION_SECRET_PATH", None)
        env.pop("HARNESS_DOTENV_LOADED", None)
        env["HARNESS_PUBLIC_BASE_URL"] = "https://from-shell.example"
        env["SMOKE_ONCE"] = "1"
        try:
            with open(env_path, "w") as handle:
                handle.write(
                    "\n".join(
                        [
                            "HARNESS_PUBLIC_BASE_URL=https://from-file.example",
                            "HARNESS_REGISTRATION_SECRET_PATH=%s" % secret.name,
                            "SIMHOURS_RELAY_KEY=from-file",
                        ]
                    )
                    + "\n"
                )
            completed = subprocess.run(
                [os.path.join(root, "scripts", "https-reach.sh"), str(port)],
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
        finally:
            if os.path.exists(env_path):
                os.unlink(env_path)
            os.unlink(secret.name)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("https://from-shell.example", completed.stdout)
        self.assertNotIn("https://from-file.example", completed.stdout)
        self.assertNotIn("from-file", completed.stdout)
        self.assertNotIn("from-file", completed.stderr)
        self.assertNotIn("registration-secret", completed.stdout)
        self.assertNotIn("registration-secret", completed.stderr)


if __name__ == "__main__":
    unittest.main()
