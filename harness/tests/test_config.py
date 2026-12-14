import logging
import os
import tempfile
import unittest

from harness.config import start


def _env(secret_path):
    return {
        "HARNESS_LISTEN_ADDRESS": "127.0.0.1:9",
        "HARNESS_PUBLIC_BASE_URL": "https://harness.example",
        "HARNESS_DATABASE_URL": "postgres://user:db-secret-pass@localhost/harness",
        "HARNESS_REGISTRATION_SECRET_PATH": secret_path,
        "HARNESS_NAME": "delivery-harness",
        "HARNESS_VERSION": "0.0.0",
        "HARNESS_REPO_URL": "https://github.com/elbetel90/delivery-harness",
        "HARNESS_HARNESSES": "pi",
        "HARNESS_MODELS": "tier_1, tier_3",
        "GITHUB_TOKEN": "ghp_personal_token_should_not_load",
    }


class ConfigStartTest(unittest.TestCase):
    def test_missing_secret_exits_before_bind(self):
        cases = ["", os.path.join(tempfile.gettempdir(), "missing-registration-secret")]
        handle = tempfile.NamedTemporaryFile(mode="w", delete=False)
        try:
            handle.write("   \n")
            handle.close()
            cases.append(handle.name)
            for path in cases:
                bound = []
                with self.assertRaises(SystemExit) as caught:
                    start(_env(path), bind=lambda address: bound.append(address))
                self.assertEqual(caught.exception.code, 1)
                self.assertEqual(bound, [])
        finally:
            os.unlink(handle.name)

    def test_present_secret_loads_describe_fields_and_binds(self):
        secret = "registration-secret-value"
        bound = []
        path = self._write_secret(secret)
        try:
            config = start(_env(path), bind=lambda address: bound.append(address))
        finally:
            os.unlink(path)
        self.assertEqual(bound, ["127.0.0.1:9"])
        self.assertEqual(config.registration_secret, secret)
        self.assertEqual(config.name, "delivery-harness")
        self.assertEqual(config.version, "0.0.0")
        self.assertEqual(config.repo_url, "https://github.com/elbetel90/delivery-harness")
        self.assertEqual(config.public_base_url, "https://harness.example")
        self.assertEqual(config.database_url, "postgres://user:db-secret-pass@localhost/harness")
        self.assertEqual(config.harnesses, ["pi"])
        self.assertEqual(config.models, ["tier_1", "tier_3"])
        self.assertNotIn("ghp_personal_token_should_not_load", vars(config).values())

    def test_startup_log_omits_secret(self):
        secret = "registration-secret-value"
        path = self._write_secret(secret)
        try:
            with self.assertLogs("harness.config", level=logging.INFO) as captured:
                start(_env(path), bind=lambda address: None)
        finally:
            os.unlink(path)
        text = "\n".join(captured.output)
        self.assertNotIn(secret, text)
        self.assertNotIn("db-secret-pass", text)
        self.assertNotIn("ghp_personal_token_should_not_load", text)

    def _write_secret(self, secret):
        handle = tempfile.NamedTemporaryFile(mode="w", delete=False)
        handle.write(secret + "\n")
        handle.close()
        return handle.name


if __name__ == "__main__":
    unittest.main()
