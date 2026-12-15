import os
import tempfile
import unittest

from harness.migrate import apply, connect
from harness.mold import HOLDOUT, TOKEN, read, store


def _decision(statement, question_id, is_default):
    return {
        "statement": statement,
        "reason": "recorded for the mold",
        "is_default": is_default,
        "question_id": question_id,
    }


def _document(version, rules="Ship a returns desk."):
    return {
        "version": version,
        "rules": rules,
        "services": "help desk, payments",
        "success_measures": "routine tickets close without a person",
        "decisions": [
            _decision("Use the written fallback.", "B34", True),
            _decision("Ask the person and keep the answer.", "B35", False),
        ],
        "answers": [
            {
                "persona": "rosa",
                "question": "What does success mean?",
                "answer": "Most routine tickets close without a person.",
            }
        ],
    }


class MoldTest(unittest.TestCase):
    def test_default_and_question_id_survive_read_back(self):
        connection, path = self._database()
        try:
            self._product(connection, "product-1")
            body = _document("1")
            store(
                "product-1",
                body["version"],
                body["rules"],
                body["services"],
                body["success_measures"],
                body["decisions"],
                body["answers"],
                connection,
            )
            loaded = read("product-1", "1", connection)
            defaults = [item for item in loaded["decisions"] if item["is_default"] is True]
            answered = [item for item in loaded["decisions"] if item["is_default"] is False]
            self.assertEqual(len(defaults), 1)
            self.assertEqual(len(answered), 1)
            self.assertIs(defaults[0]["is_default"], True)
            self.assertEqual(defaults[0]["question_id"], "B34")
            self.assertIs(answered[0]["is_default"], False)
            self.assertEqual(answered[0]["question_id"], "B35")
            self.assertEqual(loaded["answers"], body["answers"])
        finally:
            connection.close()
            os.unlink(path)

    def test_version_1_stays_readable_when_version_2_is_current(self):
        connection, path = self._database()
        try:
            self._product(connection, "product-1")
            first = _document("1", rules="version one rules")
            second = _document("2", rules="version two rules")
            store(
                "product-1",
                first["version"],
                first["rules"],
                first["services"],
                first["success_measures"],
                first["decisions"],
                first["answers"],
                connection,
            )
            store(
                "product-1",
                second["version"],
                second["rules"],
                second["services"],
                second["success_measures"],
                second["decisions"],
                second["answers"],
                connection,
            )
            current = connection.execute(
                "SELECT current_mold_version FROM products WHERE product_id = 'product-1'"
            ).fetchone()
            self.assertEqual(current["current_mold_version"], "2")
            loaded = read("product-1", "1", connection)
            self.assertEqual(loaded["rules"], "version one rules")
            self.assertEqual(loaded["version"], "1")
            rows = connection.execute(
                "SELECT version, rules FROM mold_versions WHERE product_id = 'product-1' "
                "ORDER BY version"
            ).fetchall()
            self.assertEqual([row["version"] for row in rows], ["1", "2"])
            self.assertEqual(rows[0]["rules"], "version one rules")
        finally:
            connection.close()
            os.unlink(path)

    def test_token_and_holdout_text_are_not_stored(self):
        connection, path = self._database()
        holdout = tempfile.mkdtemp()
        previous = os.environ.get("HARNESS_HOLDOUT_DIR")
        try:
            connection.execute(
                "INSERT INTO runs (run_id, factory_token, app_token) "
                "VALUES ('run-1', 'factory-token-value', 'app-token-value')"
            )
            holdout_body = "hidden check: refund the pan only"
            with open(os.path.join(holdout, "check.txt"), "w") as handle:
                handle.write(holdout_body)
            os.environ["HARNESS_HOLDOUT_DIR"] = holdout
            self._product(connection, "product-1")
            self._refuse(connection, "rules include factory-token-value", TOKEN)
            self._refuse(connection, "services include app-token-value here", TOKEN)
            self._refuse(connection, holdout_body, HOLDOUT)
            self.assertEqual(
                connection.execute("SELECT COUNT(*) AS n FROM mold_versions").fetchone()["n"],
                0,
            )
            pointer = connection.execute(
                "SELECT current_mold_version FROM products WHERE product_id = 'product-1'"
            ).fetchone()
            self.assertIsNone(pointer["current_mold_version"])
        finally:
            if previous is None:
                os.environ.pop("HARNESS_HOLDOUT_DIR", None)
            else:
                os.environ["HARNESS_HOLDOUT_DIR"] = previous
            connection.close()
            os.unlink(path)
            os.unlink(os.path.join(holdout, "check.txt"))
            os.rmdir(holdout)

    def _refuse(self, connection, rules, message):
        body = _document("1", rules=rules)
        with self.assertRaises(ValueError) as caught:
            store(
                "product-1",
                body["version"],
                body["rules"],
                body["services"],
                body["success_measures"],
                body["decisions"],
                body["answers"],
                connection,
            )
        self.assertEqual(str(caught.exception), message)

    def _product(self, connection, product_id):
        connection.execute(
            "INSERT INTO products (product_id, client_name) VALUES (?, 'Example Goods')",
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
