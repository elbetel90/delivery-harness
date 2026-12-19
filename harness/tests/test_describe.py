import json
import time
import unittest

from harness.config import load_config
from harness.front_door.describe import describe, describe_identity

_ENV = {
    "HARNESS_NAME": "delivery-harness",
    "HARNESS_VERSION": "0.0.0",
    "HARNESS_REPO_URL": "https://github.com/elbetel90/delivery-harness",
    "HARNESS_HARNESSES": "pi, shell",
    "HARNESS_MODELS": "small, large",
}


class DescribeTest(unittest.TestCase):
    def test_payload_is_the_contract_identity_without_tokens(self):
        config = load_config(_ENV)
        config.registration_secret = "registration-secret-value"
        config.database_url = "sqlite:///factory.db"
        payload = describe_identity(config)
        self.assertEqual(payload["contract_version"], "1")
        self.assertIsInstance(payload["contract_version"], str)
        self.assertEqual(payload["name"], "delivery-harness")
        self.assertEqual(payload["version"], "0.0.0")
        self.assertEqual(payload["repo_url"], "https://github.com/elbetel90/delivery-harness")
        self.assertEqual(payload["harnesses"], ["pi", "shell"])
        self.assertEqual(payload["models"], ["small", "large"])
        self.assertEqual(
            sorted(payload.keys()),
            ["contract_version", "harnesses", "models", "name", "repo_url", "version"],
        )
        encoded = json.dumps(payload)
        self.assertNotIn("registration-secret-value", encoded)
        self.assertNotIn("factory.db", encoded)

    def test_fifty_calls_each_return_within_one_second(self):
        for _ in range(50):
            started = time.time()
            payload = describe({}, _ENV)
            elapsed = time.time() - started
            self.assertLess(elapsed, 1)
            self.assertEqual(payload["contract_version"], "1")
            self.assertEqual(payload["harnesses"], ["pi", "shell"])


if __name__ == "__main__":
    unittest.main()
