import os
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

import harness.ledger as ledger
from harness.ledger import FAILED_BEFORE_COMMIT, append
from harness.migrate import apply, connect


class LedgerTest(unittest.TestCase):
    def test_stage_completion_writes_all_nine_fields(self):
        connection, path = self._database()
        try:
            written = append(
                "product-1",
                "implement",
                "pi",
                "tier_1",
                10,
                Decimal("1.25"),
                "1500ms",
                "0",
                "abc123",
                connection,
            )
            self.assertEqual(list(written.keys()), list(ledger._FIELDS))
            row = connection.execute(
                "SELECT product_id, stage, harness, model, tokens, cost, time, "
                "outcome, \"commit\" FROM stage_runs"
            ).fetchone()
            self.assertEqual(row["product_id"], "product-1")
            self.assertEqual(row["stage"], "implement")
            self.assertEqual(row["harness"], "pi")
            self.assertEqual(row["model"], "tier_1")
            self.assertIs(type(row["tokens"]), int)
            self.assertEqual(row["tokens"], 10)
            self.assertEqual(row["cost"], "1.25")
            self.assertEqual(row["time"], "1500ms")
            self.assertEqual(row["outcome"], "0")
            self.assertEqual(row["commit"], "abc123")
            for name in ("product_id", "stage", "harness", "model", "time", "outcome", "commit"):
                self.assertTrue(row[name])
        finally:
            connection.close()
            os.unlink(path)

    def test_null_commit_only_when_outcome_says_the_stage_failed_first(self):
        connection, path = self._database()
        try:
            append(
                "product-1",
                "implement",
                "pi",
                "tier_1",
                0,
                Decimal("0"),
                "10ms",
                FAILED_BEFORE_COMMIT,
                None,
                connection,
            )
            row = connection.execute(
                "SELECT outcome, \"commit\" FROM stage_runs"
            ).fetchone()
            self.assertEqual(row["outcome"], FAILED_BEFORE_COMMIT)
            self.assertIsNone(row["commit"])
            with self.assertRaises(ValueError):
                append(
                    "product-1",
                    "implement",
                    "pi",
                    "tier_1",
                    0,
                    Decimal("0"),
                    "10ms",
                    "0",
                    None,
                    connection,
                )
            self.assertEqual(
                connection.execute("SELECT COUNT(*) AS n FROM stage_runs").fetchone()["n"],
                1,
            )
        finally:
            connection.close()
            os.unlink(path)

    def test_update_is_not_on_the_api(self):
        self.assertFalse(hasattr(ledger, "update"))
        self.assertFalse(callable(getattr(ledger, "update", None)))

    def test_application_code_does_not_update_stage_runs(self):
        root = Path(__file__).resolve().parents[1]
        hits = []
        for path in sorted(root.rglob("*.py")):
            if "tests" in path.parts or "__pycache__" in path.parts:
                continue
            for number, line in enumerate(path.read_text().splitlines(), 1):
                lowered = line.lower()
                if "stage_runs" in lowered and "update" in lowered:
                    hits.append("%s:%s" % (path, number))
        self.assertEqual(hits, [])

    def test_cost_rejects_a_float_and_tokens_reject_a_boolean(self):
        connection, path = self._database()
        try:
            with self.assertRaises(ValueError):
                append(
                    "product-1",
                    "implement",
                    "pi",
                    "tier_1",
                    10,
                    1.25,
                    "1500ms",
                    "0",
                    "abc123",
                    connection,
                )
            with self.assertRaises(ValueError):
                append(
                    "product-1",
                    "implement",
                    "pi",
                    "tier_1",
                    True,
                    Decimal("1.25"),
                    "1500ms",
                    "0",
                    "abc123",
                    connection,
                )
            self.assertEqual(
                connection.execute("SELECT COUNT(*) AS n FROM stage_runs").fetchone()["n"],
                0,
            )
        finally:
            connection.close()
            os.unlink(path)

    def _database(self):
        handle = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
        path = handle.name
        handle.close()
        connection = connect(path)
        apply(connection)
        return connection, path


if __name__ == "__main__":
    unittest.main()
