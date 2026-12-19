import os
import tempfile
import unittest
from decimal import Decimal

from harness.migrate import apply, connect
from harness.money import record_approval, record_decision, record_effect


class MoneyEffectTest(unittest.TestCase):
    def test_second_money_key_keeps_the_first_amount(self):
        connection, path = self._database()
        try:
            first = record_effect(
                "ticket-9:line-1:refund",
                "payments_refund",
                Decimal("45") + Decimal("6.95"),
                "ticket-9",
                "line-1",
                "v1",
                connection,
            )
            self.assertEqual(first["result"], "created")
            self.assertEqual(first["amount"], "51.95")
            second = record_effect(
                "ticket-9:line-1:refund",
                "payments_refund",
                Decimal("999.99"),
                "ticket-9",
                "line-1",
                "v2",
                connection,
            )
            self.assertEqual(second["result"], "already exists")
            self.assertEqual(second["amount"], "51.95")
            row = connection.execute(
                "SELECT amount, version FROM money_effects WHERE idempotency_key = ?",
                ("ticket-9:line-1:refund",),
            ).fetchone()
            self.assertEqual(row["amount"], "51.95")
            self.assertEqual(row["version"], "v1")
            self.assertEqual(
                connection.execute("SELECT COUNT(*) AS n FROM money_effects").fetchone()["n"],
                1,
            )
        finally:
            connection.close()
            os.unlink(path)

    def test_float_amount_is_rejected(self):
        connection, path = self._database()
        try:
            with self.assertRaises(ValueError):
                record_effect(
                    "ticket-9:line-1:refund",
                    "payments_refund",
                    45 + 6.95,
                    "ticket-9",
                    "line-1",
                    "v1",
                    connection,
                )
            self.assertEqual(
                connection.execute("SELECT COUNT(*) AS n FROM money_effects").fetchone()["n"],
                0,
            )
        finally:
            connection.close()
            os.unlink(path)

    def test_second_approval_key_keeps_the_first_amount(self):
        connection, path = self._database()
        try:
            first = record_approval(
                "approval-1",
                "ticket-9",
                "line-1",
                Decimal("412.00"),
                "v1",
                "R1, R5, R10",
                "ticket-9:line-1:approval",
                connection=connection,
            )
            second = record_approval(
                "approval-2",
                "ticket-9",
                "line-1",
                Decimal("1.00"),
                "v1",
                "R1, R5, R10",
                "ticket-9:line-1:approval",
                event_id="event-1",
                decision="approved",
                connection=connection,
            )
            self.assertEqual(first["result"], "created")
            self.assertEqual(second["result"], "already exists")
            self.assertEqual(second["amount"], "412.00")
            row = connection.execute(
                "SELECT amount, approval_id, decision FROM approval_links "
                "WHERE idempotency_key = ?",
                ("ticket-9:line-1:approval",),
            ).fetchone()
            self.assertEqual(row["amount"], "412.00")
            self.assertEqual(row["approval_id"], "approval-1")
            self.assertIsNone(row["decision"])
            self.assertEqual(
                connection.execute("SELECT COUNT(*) AS n FROM approval_links").fetchone()["n"],
                1,
            )
            decided = record_decision(
                "ticket-9:line-1:approval", "approved", "event-1", connection
            )
            self.assertEqual(decided["result"], "created")
            self.assertEqual(decided["amount"], "412.00")
            again = record_decision(
                "ticket-9:line-1:approval", "rejected", "event-2", connection
            )
            self.assertEqual(again["result"], "already exists")
            row = connection.execute(
                "SELECT amount, decision, event_id FROM approval_links "
                "WHERE idempotency_key = ?",
                ("ticket-9:line-1:approval",),
            ).fetchone()
            self.assertEqual(row["amount"], "412.00")
            self.assertEqual(row["decision"], "approved")
            self.assertEqual(row["event_id"], "event-1")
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
