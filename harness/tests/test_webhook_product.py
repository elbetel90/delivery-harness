import os
import tempfile
import unittest

from harness.front_door.deliver import product_for_webhook
from harness.migrate import apply, connect


class WebhookProductTest(unittest.TestCase):
    """Earlier runs' products stay live. A webhook that names neither a product
    nor a run belongs to the latest run's product, not to nobody."""

    def setUp(self):
        handle, self.path = tempfile.mkstemp(suffix=".sqlite")
        os.close(handle)
        self.saved = os.environ.get("HARNESS_DATABASE_URL")
        os.environ["HARNESS_DATABASE_URL"] = self.path
        connection = connect(self.path)
        apply(connection)
        for product, run, accepted in (("p-old", "run-1", "2026-12-16T12:00:00Z"),
                                       ("p-new", "run-2", "2026-12-16T15:00:00Z")):
            connection.execute("INSERT INTO products (product_id, client_name) VALUES (?, 'c')", (product,))
            connection.execute(
                "INSERT INTO orders (order_id, run_id, kind, product_id, state, accepted_at) "
                "VALUES (?, ?, 'new_product', ?, 'live', ?)", ("o-" + product, run, product, accepted))
            connection.execute("INSERT INTO live_pointers (product_id, live_version_id) VALUES (?, 'v')", (product,))
        connection.commit()
        connection.close()

    def tearDown(self):
        if self.saved is None:
            os.environ.pop("HARNESS_DATABASE_URL", None)
        else:
            os.environ["HARNESS_DATABASE_URL"] = self.saved
        os.unlink(self.path)

    def test_no_product_and_no_run_is_the_latest_runs_product(self):
        self.assertEqual(product_for_webhook(None, None), "p-new")

    def test_a_named_run_wins(self):
        self.assertEqual(product_for_webhook(None, "run-1"), "p-old")

    def test_a_named_product_wins(self):
        self.assertEqual(product_for_webhook("p-old", "run-2"), "p-old")


if __name__ == "__main__":
    unittest.main()
