import os
import sqlite3
import tempfile
import unittest

from harness.migrate import apply, connect
from harness.releases import live_version, add_release, move_pointer


class FailOnSecondUpdate:
    """Delegates to a connection and raises on the second UPDATE."""

    def __init__(self, connection):
        self.connection = connection
        self.updates = 0

    def execute(self, sql, parameters=()):
        first = sql.lstrip().split(None, 1)[0].upper()
        if first == "UPDATE":
            self.updates += 1
            if self.updates == 2:
                raise sqlite3.OperationalError("mid-write failure")
        return self.connection.execute(sql, parameters)

    def __getattr__(self, name):
        return getattr(self.connection, name)


class PointerTest(unittest.TestCase):
    def test_moving_to_the_second_release_leaves_one_live(self):
        connection, path = self._database()
        try:
            self._product(connection, "product-1")
            add_release(
                "product-1", "v1", "https://git.example/app", "sha-1", connection=connection
            )
            add_release(
                "product-1",
                "v2",
                "https://git.example/app",
                "sha-2",
                image_digest=None,
                notes="second",
                connection=connection,
            )
            move_pointer("product-1", "v1", connection)
            result = move_pointer("product-1", "v2", connection)
            self.assertEqual(result["previous_version_id"], "v1")
            self.assertEqual(result["live_version_id"], "v2")
            product = connection.execute(
                "SELECT live_version_id, previous_version_id FROM products "
                "WHERE product_id = 'product-1'"
            ).fetchone()
            pointer = connection.execute(
                "SELECT live_version_id, previous_version_id FROM live_pointers "
                "WHERE product_id = 'product-1'"
            ).fetchone()
            self.assertEqual(product["live_version_id"], "v2")
            self.assertEqual(product["previous_version_id"], "v1")
            self.assertEqual(tuple(pointer), tuple(product))
            live_rows = connection.execute(
                "SELECT version FROM releases WHERE product_id = 'product-1' AND live = 1"
            ).fetchall()
            self.assertEqual([row["version"] for row in live_rows], ["v2"])
            self.assertEqual(live_version("product-1", connection), "v2")
            add_release(
                "product-1", "v3", "https://git.example/app", "sha-3", connection=connection
            )
            self.assertEqual(live_version("product-1", connection), "v2")
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) AS n FROM releases "
                    "WHERE product_id = 'product-1' AND live = 1"
                ).fetchone()["n"],
                1,
            )
        finally:
            connection.close()
            os.unlink(path)

    def test_failed_mid_write_rolls_back(self):
        connection, path = self._database()
        try:
            self._product(connection, "product-1")
            add_release(
                "product-1", "v1", "https://git.example/app", "sha-1", connection=connection
            )
            add_release(
                "product-1", "v2", "https://git.example/app", "sha-2", connection=connection
            )
            move_pointer("product-1", "v1", connection)
            failing = FailOnSecondUpdate(connection)
            with self.assertRaises(sqlite3.OperationalError):
                move_pointer("product-1", "v2", failing)
            product = connection.execute(
                "SELECT live_version_id, previous_version_id FROM products "
                "WHERE product_id = 'product-1'"
            ).fetchone()
            pointer = connection.execute(
                "SELECT live_version_id, previous_version_id FROM live_pointers "
                "WHERE product_id = 'product-1'"
            ).fetchone()
            self.assertEqual(product["live_version_id"], "v1")
            self.assertIsNone(product["previous_version_id"])
            self.assertEqual(pointer["live_version_id"], "v1")
            self.assertIsNone(pointer["previous_version_id"])
            live_rows = connection.execute(
                "SELECT version FROM releases WHERE product_id = 'product-1' AND live = 1"
            ).fetchall()
            self.assertEqual([row["version"] for row in live_rows], ["v1"])
            self.assertEqual(live_version("product-1", connection), "v1")
        finally:
            connection.close()
            os.unlink(path)

    def _product(self, connection, product_id):
        connection.execute(
            "INSERT INTO products (product_id, client_name, repo_url) "
            "VALUES (?, 'Example Goods', 'https://git.example/app')",
            (product_id,),
        )

    def _database(self):
        handle = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
        path = handle.name
        handle.close()
        connection = connect(path)
        apply(connection)
        return connection, path


if __name__ == "__main__":
    unittest.main()
