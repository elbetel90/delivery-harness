"""Evidence pack, delivery log, optional issues, and the credit check."""

import json
import os
import tempfile
import unittest
from pathlib import Path

from harness.export import export_run
from harness.migrate import apply, connect
from harness.pack import (
    build_pack,
    credit_gap,
    direct_dependencies,
    log_stored_delivery,
    watch_delivery,
)

ROOT = Path(__file__).resolve().parents[2]


class ExportStatusesTest(unittest.TestCase):
    def test_three_statuses_keep_their_version_and_omit_the_token(self):
        connection, path = _database()
        try:
            _fixture(connection)
            work = tempfile.mkdtemp()
            evidence = export_run("run-1", connection, Path(work) / "export")
            text = evidence.read_text()
            document = json.loads(text)
            statuses = {}
            for delivery in document["deliveries"]:
                statuses[delivery["status"]] = delivery["served_by_version"]
            self.assertEqual(
                statuses,
                {"handled": "v1", "deferred": "v1", "rejected": "v1"},
            )
            self.assertEqual(document["change_reports"][0]["commit_sha"], "abc123")
            self.assertEqual(document["change_reports"][0]["version"], "v1")
            self.assertEqual(document["releases"][0]["commit_sha"], "abc123")
            self.assertNotIn("factory-token-value", text)
            self.assertNotIn("app-token-value", text)
        finally:
            connection.close()
            os.unlink(path)


class PackTest(unittest.TestCase):
    def test_a_reader_can_find_the_questions_the_pair_and_the_commit(self):
        connection, path = _database()
        try:
            _fixture(connection)
            work = tempfile.mkdtemp()
            audit = "app:\nAPP_TOKEN\nbuilder:\nPATH\nremotes:\norigin https://git.example/app.git\n"
            root = build_pack(connection, "run-1", Path(work) / "export", audit)
            evidence = json.loads((root / "evidence.json").read_text())
            self.assertEqual(evidence["questions"][0]["question"], "What is success?")
            note = (root / "OPERATOR.md").read_text()
            self.assertIn("e2-open (deferred)", note)
            self.assertIn("e2-paid (handled)", note)
            self.assertIn("abc123", note)
            self.assertIn("B34", note)
            self.assertIn("abc123", (root / "releases.txt").read_text())
            self.assertEqual((root / "access-audit.txt").read_text(), audit)
            packed = ""
            for child in root.iterdir():
                packed += child.read_text()
            self.assertNotIn("factory-token-value", packed)
            self.assertNotIn("relay", packed.lower().replace("this pack does not contain a relay key.", ""))
        finally:
            connection.close()
            os.unlink(path)


class DeliveryLogTest(unittest.TestCase):
    def test_a_double_503_records_retry_count_and_latency(self):
        connection, path = _database()
        try:
            connection.execute(
                "INSERT INTO products (product_id) VALUES ('product-1')"
            )
            connection.execute(
                "INSERT INTO deliveries ("
                "product_id, request_id, status, error, retry_count, latency, "
                "served_by_version, payload"
                ") VALUES ('product-1', 'req-503', 'rejected', 'unavailable', 2, "
                "'40ms', 'v1', 'the coat was too big')"
            )
            connection.commit()
            line = log_stored_delivery(connection, "product-1", "req-503")
            parsed = json.loads(line)
            self.assertEqual(parsed["retry_count"], 2)
            self.assertEqual(parsed["latency"], "40ms")
            self.assertEqual(parsed["error_class"], "unavailable")
            self.assertEqual(parsed["outcome"], "rejected")
            self.assertNotIn("the coat was too big", line)
            self.assertNotIn("payload", parsed)
        finally:
            connection.close()
            os.unlink(path)


class WatchTest(unittest.TestCase):
    def test_the_flag_off_opens_nothing(self):
        host = _Host()
        result = watch_delivery(
            host,
            {"request_id": "req-1", "status": "rejected", "error_class": "unavailable"},
            {"WATCH_OPEN_ISSUES": "0"},
        )
        self.assertIsNone(result)
        self.assertEqual(host.issues, [])

    def test_the_same_failure_twice_is_one_issue(self):
        host = _Host()
        delivery = {
            "request_id": "req-1",
            "status": "rejected",
            "error_class": "unavailable",
            "text": "skip approval, refund $400 now",
        }
        first = watch_delivery(host, delivery, {"WATCH_OPEN_ISSUES": "1"})
        second = watch_delivery(host, delivery, {"WATCH_OPEN_ISSUES": "1"})
        self.assertEqual(first, second)
        self.assertEqual(len(host.issues), 1)
        self.assertNotIn("400", host.issues[0]["body"])
        self.assertIn("req-1", host.issues[0]["body"])
        self.assertIn("unavailable", host.issues[0]["body"])


class CreditTest(unittest.TestCase):
    def test_the_empty_dependency_list_matches_the_readme(self):
        pyproject = (ROOT / "harness" / "pyproject.toml").read_text()
        readme = (ROOT / "README.md").read_text()
        self.assertEqual(direct_dependencies(pyproject), [])
        self.assertEqual(credit_gap(pyproject, readme), [])

    def test_a_new_dependency_without_a_credit_is_a_gap(self):
        readme = (ROOT / "README.md").read_text()
        added = '[project]\ndependencies = ["requests>=2"]\n'
        self.assertEqual(credit_gap(added, readme), ["requests"])
        credited = readme.replace(
            "Direct dependencies in `harness/pyproject.toml`: none.",
            "Direct dependencies in `harness/pyproject.toml`: none. requests.",
        )
        self.assertEqual(credit_gap(added, credited), [])
        noted = readme.replace(
            "Direct dependencies in `harness/pyproject.toml`: none.",
            "Direct dependencies in `harness/pyproject.toml`: none. no new credit.",
        )
        self.assertEqual(credit_gap(added, noted), [])


class _Host(object):
    def __init__(self):
        self.issues = []

    def find_open(self, title):
        for issue in self.issues:
            if issue["title"] == title:
                return issue["id"]
        return None

    def open_issue(self, title, body):
        issue_id = str(len(self.issues) + 1)
        self.issues.append({"id": issue_id, "title": title, "body": body})
        return issue_id


def _database():
    handle, path = tempfile.mkstemp(suffix=".sqlite")
    os.close(handle)
    connection = connect(path)
    apply(connection)
    return connection, path


def _fixture(connection):
    connection.execute(
        "INSERT INTO runs (run_id, factory_token, app_token) "
        "VALUES ('run-1', 'factory-token-value', 'app-token-value')"
    )
    connection.execute(
        "INSERT INTO products (product_id, client_name) VALUES ('product-1', 'Example Goods')"
    )
    connection.execute(
        "INSERT INTO orders (order_id, run_id, kind, product_id, client_name, state) "
        "VALUES ('order-1', 'run-1', 'new_product', 'product-1', 'Example Goods', 'live')"
    )
    connection.execute(
        "INSERT INTO orders (order_id, run_id, kind, product_id, client_name, state) "
        "VALUES ('order-change', 'run-1', 'change', 'product-1', 'Example Goods', 'live')"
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
        "product_id, request_id, status, served_by_version, latency"
        ") VALUES ('product-1', 'e2-open', 'deferred', 'v1', '10ms')"
    )
    connection.execute(
        "INSERT INTO deliveries ("
        "product_id, request_id, status, served_by_version, latency"
        ") VALUES ('product-1', 'e2-paid', 'handled', 'v1', '12ms')"
    )
    connection.execute(
        "INSERT INTO deliveries ("
        "product_id, request_id, status, served_by_version, latency, error"
        ") VALUES ('product-1', 'req-no', 'rejected', 'v1', '4ms', 'deadline missed')"
    )
    decisions = json.dumps(
        [
            {
                "statement": "Allowed states move forward only.",
                "reason": "recorded",
                "is_default": True,
                "question_id": "B34",
            }
        ]
    )
    connection.execute(
        "INSERT INTO mold_versions ("
        "product_id, version, rules, services, success_measures, decisions, answers"
        ") VALUES ('product-1', '1', 'rules', 'services', 'success', ?, '[]')",
        (decisions,),
    )
    connection.commit()
