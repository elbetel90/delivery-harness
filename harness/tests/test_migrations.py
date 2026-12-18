import os
import sqlite3
import unittest

from harness.migrate import apply, connect


class MigrationTest(unittest.TestCase):
    def test_second_run_on_empty_database_is_a_noop(self):
        connection = connect()
        first = apply(connection)
        self.assertEqual(
            first,
            [
                "001_schema.sql",
                "002_jobs.sql",
                "003_run_deadline.sql",
                "004_mold_answers.sql",
                "005_question_log.sql",
                "006_approval_key.sql",
                "007_view_document.sql",
                "008_stage_evidence.sql",
                "009_delivery_model_cost.sql",
                "010_gate_results.sql",
                "011_release_process.sql",
            "012_relay_messages.sql",
            "013_world_order_id.sql",
            "014_order_time.sql",
            ],
        )
        delivery_columns = [
            row["name"] for row in connection.execute("PRAGMA table_info(deliveries)")
        ]
        self.assertIn("model_cost", delivery_columns)
        self.assertIn("flight", delivery_columns)
        release_columns = [
            row["name"] for row in connection.execute("PRAGMA table_info(releases)")
        ]
        self.assertIn("checks_approved_by", release_columns)
        self.assertIn("checks_read", release_columns)
        self.assertIn("pid", release_columns)
        self.assertIn("port", release_columns)
        gate_columns = [
            row["name"] for row in connection.execute("PRAGMA table_info(gate_results)")
        ]
        self.assertIn("failing_ids", gate_columns)
        self.assertIn("elapsed_ms", gate_columns)
        run_columns = [row["name"] for row in connection.execute("PRAGMA table_info(runs)")]
        self.assertIn("view_document", run_columns)
        question_columns = [row["name"] for row in connection.execute("PRAGMA table_info(questions)")]
        self.assertIn("asked_at", question_columns)
        self.assertIn("sequence", question_columns)
        mold_columns = [row["name"] for row in connection.execute("PRAGMA table_info(mold_versions)")]
        self.assertIn("answers", mold_columns)
        columns = [row["name"] for row in connection.execute("PRAGMA table_info(runs)")]
        self.assertIn("expires_at", columns)
        connection.execute("INSERT INTO orders (order_id) VALUES ('kept')")
        connection.execute(
            "INSERT INTO stage_runs (product_id, stage) VALUES ('p', 'analyse')"
        )
        second = apply(connection)
        self.assertEqual(second, [])
        self.assertEqual(
            connection.execute("SELECT order_id FROM orders").fetchone()["order_id"],
            "kept",
        )
        with self.assertRaises(sqlite3.IntegrityError):
            connection.execute("UPDATE stage_runs SET stage = 'plan'")
        with self.assertRaises(sqlite3.IntegrityError):
            connection.execute("DELETE FROM stage_runs")

    def test_duplicate_order_id_is_rejected(self):
        connection = connect()
        apply(connection)
        connection.execute("INSERT INTO orders (order_id) VALUES ('order-1')")
        with self.assertRaises(sqlite3.IntegrityError):
            connection.execute("INSERT INTO orders (order_id) VALUES ('order-1')")

    def test_duplicate_delivery_is_rejected(self):
        connection = connect()
        apply(connection)
        connection.execute(
            "INSERT INTO deliveries (product_id, request_id) VALUES ('product-1', 'req-1')"
        )
        with self.assertRaises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO deliveries (product_id, request_id) VALUES ('product-1', 'req-1')"
            )

    def test_duplicate_money_key_is_rejected(self):
        connection = connect()
        apply(connection)
        connection.execute(
            "INSERT INTO money_effects (idempotency_key) VALUES ('ticket:line:refund')"
        )
        with self.assertRaises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO money_effects (idempotency_key) VALUES ('ticket:line:refund')"
            )


if __name__ == "__main__":
    unittest.main()


class ConcurrentApplyTest(unittest.TestCase):
    def test_two_processes_on_a_fresh_file_both_succeed(self):
        import subprocess
        import sys
        import tempfile

        with tempfile.TemporaryDirectory() as folder:
            database = os.path.join(folder, "fresh.sqlite")
            code = "import sys; from harness.migrate import apply, connect; apply(connect(sys.argv[1]))"
            children = [
                subprocess.Popen([sys.executable, "-c", code, database], stderr=subprocess.PIPE)
                for _index in range(4)
            ]
            errors = [child.communicate()[1].decode() for child in children]
            self.assertEqual([child.returncode for child in children], [0, 0, 0, 0], errors)
