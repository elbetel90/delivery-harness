import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from harness.export import main
from harness.migrate import apply, connect

ROOT = Path(__file__).resolve().parents[2]


class ExportTest(unittest.TestCase):
    def test_export_includes_the_question_delivery_and_release_without_the_token(self):
        connection, database = self._database()
        self._fixture(connection)
        connection.close()
        work = tempfile.mkdtemp()
        previous_dir = os.getcwd()
        previous_db = os.environ.get("HARNESS_DATABASE_URL")
        try:
            os.environ["HARNESS_DATABASE_URL"] = database
            os.chdir(work)
            status = main(["export", "run-1"])
            self.assertEqual(status, 0)
            path = Path(work) / "export" / "run-1" / "evidence.json"
            text = path.read_text()
            document = json.loads(text)
            self.assertEqual(document["questions"][0]["question"], "What is success?")
            self.assertEqual(len(document["questions"]), 1)
            self.assertEqual(document["deliveries"][0]["request_id"], "req-1")
            self.assertEqual(document["deliveries"][0]["status"], "handled")
            self.assertEqual(document["deliveries"][0]["served_by_version"], "v1")
            self.assertEqual(document["deliveries"][0]["latency"], "12ms")
            self.assertEqual(len(document["deliveries"]), 1)
            self.assertEqual(document["releases"][0]["version"], "v1")
            self.assertEqual(len(document["releases"]), 1)
            self.assertEqual(document["orders"][0]["order_id"], "order-1")
            self.assertEqual(document["ledger"][0]["stage"], "implement")
            self.assertEqual(document["mold_versions"][0]["defaults"], ["B34"])
            self.assertIs(document["mold_versions"][0]["decisions"][0]["is_default"], True)
            self.assertNotIn("factory-token-value", text)
            self.assertNotIn("app-token-value", text)
            self.assertIsNone(document["deliveries"][0]["summary"])
        finally:
            os.chdir(previous_dir)
            if previous_db is None:
                os.environ.pop("HARNESS_DATABASE_URL", None)
            else:
                os.environ["HARNESS_DATABASE_URL"] = previous_db
            os.unlink(database)

    def test_evidence_folders_are_written_without_the_token(self):
        connection, database = self._database()
        self._fixture(connection)
        from harness.gate.results import record

        # Only the gate writes gate_results; the test uses the gate's own writer.
        record(connection, "order-1", False, ["contract:test_contract.test_x"], 1200)
        connection.commit()
        connection.close()
        work = tempfile.mkdtemp()
        previous_db = os.environ.get("HARNESS_DATABASE_URL")
        try:
            os.environ["HARNESS_DATABASE_URL"] = database
            out = Path(work) / "evidence"
            status = main(["export", "run-1", "--evidence", str(out), "--checkouts", str(Path(work) / "none")])
            self.assertEqual(status, 0)
            for folder in ("conversations", "deliveries", "ledger", "gate", "releases", "molds"):
                self.assertTrue(any((out / folder).iterdir()), folder)
            text = "".join(path.read_text() for path in out.rglob("*") if path.is_file())
            self.assertNotIn("factory-token-value", text)
            self.assertNotIn("app-token-value", text)
            self.assertIn("What is success?", (out / "conversations" / "run-1.md").read_text())
            delivery = json.loads((out / "deliveries" / "run-1.jsonl").read_text().splitlines()[0])
            self.assertEqual((delivery["request_id"], delivery["status"]), ("req-1", "handled"))
            self.assertIsNone(delivery["summary"])  # it held the token
            stage = json.loads((out / "ledger" / "run-1.jsonl").read_text().splitlines()[0])
            self.assertEqual((stage["stage"], stage["model"]), ("implement", "tier_1"))
            gate = json.loads((out / "gate" / "run-1.json").read_text())
            self.assertEqual(gate["results"][0]["failing_ids"], ["contract:test_contract.test_x"])
            self.assertIs(gate["results"][0]["pass"], False)
            releases = json.loads((out / "releases" / "run-1.json").read_text())
            self.assertEqual(releases["releases"][0]["version"], "v1")
            self.assertIsNone(releases["releases"][0]["committed_at"])  # no checkout here
            # The plain export is unchanged by the option.
            self.assertFalse((Path(work) / "export").exists())
        finally:
            if previous_db is None:
                os.environ.pop("HARNESS_DATABASE_URL", None)
            else:
                os.environ["HARNESS_DATABASE_URL"] = previous_db
            os.unlink(database)

    def test_a_bad_evidence_option_is_refused(self):
        self.assertEqual(main(["export", "run-1", "--evidence"]), 1)
        self.assertEqual(main(["export", "run-1", "--other", "x"]), 1)

    def test_export_directory_is_gitignored(self):
        completed = subprocess.run(
            ["git", "check-ignore", "-q", "export/run-1/evidence.json"],
            cwd=str(ROOT),
        )
        self.assertEqual(completed.returncode, 0)

    def _fixture(self, connection):
        connection.execute(
            "INSERT INTO runs (run_id, factory_token, app_token) "
            "VALUES ('run-1', 'factory-token-value', 'app-token-value')"
        )
        connection.execute(
            "INSERT INTO products (product_id, client_name) VALUES ('product-1', 'Example Goods')"
        )
        connection.execute(
            "INSERT INTO orders ("
            "order_id, run_id, kind, product_id, client_name, state, note"
            ") VALUES ('order-1', 'run-1', 'new_product', 'product-1', 'Example Goods', "
            "'live', 'note factory-token-value')"
        )
        connection.execute(
            "INSERT INTO questions (order_id, persona, question, answer, asked_at, sequence) "
            "VALUES ('order-1', 'rosa', 'What is success?', 'Most tickets close alone.', "
            "'2026-01-01T00:00:01Z', 1)"
        )
        connection.execute(
            "INSERT INTO releases (product_id, version, repo_url, commit_sha, live) "
            "VALUES ('product-1', 'v1', 'https://git.example/app', 'abc123', 1)"
        )
        connection.execute(
            "INSERT INTO deliveries ("
            "product_id, request_id, status, summary, served_by_version, latency"
            ") VALUES ('product-1', 'req-1', 'handled', 'factory-token-value', 'v1', '12ms')"
        )
        connection.execute(
            "INSERT INTO stage_runs ("
            "product_id, stage, harness, model, tokens, cost, time, outcome, \"commit\""
            ") VALUES ('product-1', 'implement', 'pi', 'tier_1', 10, '1.25', '1500ms', '0', 'abc123')"
        )
        decisions = json.dumps(
            [
                {
                    "statement": "factory-token-value",
                    "reason": "recorded",
                    "is_default": True,
                    "question_id": "B34",
                }
            ]
        )
        connection.execute(
            "INSERT INTO mold_versions ("
            "product_id, version, rules, services, success_measures, decisions, answers"
            ") VALUES ('product-1', '1', 'Ship a returns desk.', 'help desk', "
            "'routine tickets close', ?, '[]')",
            (decisions,),
        )
        connection.commit()

    def _database(self):
        handle = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
        path = handle.name
        handle.close()
        connection = connect(path)
        apply(connection)
        return connection, path


if __name__ == "__main__":
    unittest.main()
