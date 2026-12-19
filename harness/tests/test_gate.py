import json
import shutil
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from harness.gate.approval import AWAITING, approve_checks
from harness.gate.examine import (
    MODEL_BAR,
    OBSERVABLE,
    builder_process_list,
    examiner_command,
    run_examiner,
)
from harness.gate.results import record
from harness.gate.run import run_gate
from harness.gate.store import builder_job_spec, read_holdout_file, require_distinct_credential
from harness.migrate import apply, connect
from harness.releases import add_release, live_version
from harness.stages.plugin import stage_environment
from harness.tests.holdout_material import write_checkout
from harness.world import release as world_release

FIXTURE = "holdout fixture body for the separate store"
HARNESS = Path(__file__).resolve().parents[1]


def kit_oracle():
    share = (Decimal("120") * Decimal("60") / Decimal("140")).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    return format(share - Decimal("8.00"), "f")


def _db():
    connection = connect()
    apply(connection)
    connection.execute(
        "INSERT INTO products (product_id, client_name) VALUES ('product-1', 'Example')"
    )
    connection.execute(
        "INSERT INTO orders (order_id, product_id, state, stage) "
        "VALUES ('order-1', 'product-1', 'testing', 'evaluate')"
    )
    connection.commit()
    return connection


def _release(connection):
    add_release(
        "product-1",
        "1",
        "file:///tmp/product-1",
        "abc123",
        healthy=False,
        connection=connection,
    )


def _init_repo(path, filename, text):
    path.mkdir(parents=True)
    (path / filename).write_text(text)
    subprocess.run(["git", "-C", str(path), "init"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(path), "add", filename], check=True, capture_output=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(path),
            "-c",
            "user.email=holdout@example.com",
            "-c",
            "user.name=Holdout",
            "commit",
            "-m",
            "init",
        ],
        check=True,
        capture_output=True,
        text=True,
    )


def _tree_text(root):
    parts = []
    for path in Path(root).rglob("*"):
        if not path.is_file():
            continue
        if any(part in (".git", "__pycache__") for part in path.parts):
            continue
        if path.suffix in (".pyc", ".pyo"):
            continue
        parts.append(path.read_text())
    return "\n".join(parts)


def _environ(holdout, **extra):
    env = {
        "HOLDOUT_READ_URL": "file://%s" % holdout,
        "HOLDOUT_CREDENTIAL": "holdout-key",
        "GITHUB_APP_PRIVATE_KEY": "app-key",
    }
    env.update(extra)
    return env


class HoldoutStoreTest(unittest.TestCase):
    def test_builder_spec_has_no_holdout_remote(self):
        source = _environ(
            "/tmp/holdout",
            PATH="/usr/bin",
            ROUTE_STAGE_TIER="tier_1",
            ROUTE_ENGINE="rules",
        )
        spec = builder_job_spec(source)
        child = stage_environment(source, "tier_3")
        self.assertNotIn("HOLDOUT_READ_URL", spec)
        self.assertNotIn("HOLDOUT_CREDENTIAL", spec)
        self.assertNotIn("HOLDOUT_READ_URL", child)
        self.assertNotIn("HOLDOUT_CREDENTIAL", child)
        self.assertEqual(child.get("ROUTE_APPLY"), "1")
        self.assertNotIn("ROUTE_STAGE_TIER", child)
        self.assertNotIn("ROUTE_ENGINE", child)
        for key in list(spec) + list(child):
            self.assertNotIn("HOLDOUT", key.upper())

    def test_holdout_credential_is_not_the_app_key(self):
        with self.assertRaises(ValueError):
            require_distinct_credential(
                {"HOLDOUT_CREDENTIAL": "same-key", "GITHUB_APP_PRIVATE_KEY": "same-key"}
            )
        require_distinct_credential(
            {"HOLDOUT_CREDENTIAL": "holdout-key", "GITHUB_APP_PRIVATE_KEY": "app-key"}
        )

    def test_clone_of_the_product_repo_has_no_holdout_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            product = root / "product"
            holdout = root / "holdout"
            clone = root / "clone"
            _init_repo(product, "README.md", "product checkout\n")
            _init_repo(holdout, "fixture.txt", FIXTURE + "\n")
            subprocess.run(
                ["git", "clone", str(product), str(clone)],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertNotIn(FIXTURE, _tree_text(product))
            self.assertNotIn(FIXTURE, _tree_text(clone))
            self.assertIn(FIXTURE, read_holdout_file("file://%s" % holdout, "fixture.txt"))

    def test_factory_modules_omit_the_worked_amount(self):
        self.assertEqual(kit_oracle(), "43.43")
        gate = HARNESS / "gate"
        for path in gate.rglob("*.py"):
            self.assertNotIn("43.43", path.read_text(), str(path))


class ExaminerTest(unittest.TestCase):
    def test_examiner_writes_only_in_the_holdout_store(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            product = root / "product"
            holdout = root / "holdout"
            _init_repo(product, "README.md", "product checkout\n")
            holdout.mkdir()
            head = subprocess.run(
                ["git", "-C", str(product), "rev-parse", "HEAD"],
                check=True,
                capture_output=True,
                text=True,
            ).stdout
            connection = _db()
            _release(connection)
            secret = "registration-secret-value"
            mold = "Unused items come back within 30 days.\n%s\n" % secret
            result = run_examiner(
                connection,
                "product-1",
                "1",
                mold,
                holdout,
                product,
                {
                    "EXAMINER_MODEL": "only-model",
                    "HARNESS_BUILD_MODEL": "only-model",
                    "REGISTRATION_SECRET": secret,
                },
            )
            prompt = (holdout / "examiner_prompt.txt").read_text()
            self.assertIn("Unused items come back within 30 days.", prompt)
            self.assertIn(OBSERVABLE, prompt)
            self.assertNotIn(secret, prompt)
            self.assertNotIn("diff --git a/desk.py", prompt)
            self.assertTrue((holdout / "checks" / "outcomes.txt").is_file())
            self.assertFalse((product / "checks").exists())
            self.assertNotIn(secret, _tree_text(holdout))
            status = subprocess.run(
                ["git", "-C", str(product), "status", "--porcelain"],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertEqual(status.stdout, "")
            again = subprocess.run(
                ["git", "-C", str(product), "rev-parse", "HEAD"],
                check=True,
                capture_output=True,
                text=True,
            ).stdout
            self.assertEqual(again, head)
            pid = int((holdout / "examiner.pid").read_text().strip())
            self.assertNotEqual(pid, os.getpid())
            self.assertNotIn(result["command"], builder_process_list(
                {"HARNESS_BUILD_CMD": "echo build"}
            ))
            self.assertNotEqual(examiner_command(), ["echo", "build"])
            notes = connection.execute(
                "SELECT notes FROM releases WHERE product_id = 'product-1'"
            ).fetchone()["notes"]
            self.assertIn(MODEL_BAR, notes)
            connection.close()

    def test_different_models_do_not_record_the_bar(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            product = root / "product"
            holdout = root / "holdout"
            _init_repo(product, "README.md", "product checkout\n")
            holdout.mkdir()
            connection = _db()
            _release(connection)
            result = run_examiner(
                connection,
                "product-1",
                "1",
                "Clients may return unused items within 30 days.\n",
                holdout,
                product,
                {
                    "EXAMINER_MODEL": "examiner-model",
                    "HARNESS_BUILD_MODEL": "builder-model",
                },
            )
            self.assertIsNone(result["bar"])
            notes = connection.execute(
                "SELECT notes FROM releases WHERE product_id = 'product-1'"
            ).fetchone()["notes"]
            self.assertFalse(notes)
            connection.close()


def _contract_passes(_repo, _environ):
    return True, [], ["contract:stub"]


class ReleaseGateTest(unittest.TestCase):
    """The held-back checks, for a client the store covers; the contract gate stands in."""

    def _gate(self, connection, product, holdout, command, **extra):
        connection.execute("UPDATE orders SET client_name = 'Example' WHERE order_id = 'order-1'")
        Path(str(holdout), "covers.json").write_text(json.dumps({"clients": ["Example"]}))
        return run_gate(
            connection,
            "order-1",
            product,
            command,
            "1",
            _environ(holdout, **extra),
            contract=_contract_passes,
        )

    def test_failing_holdout_fails_the_order_and_does_not_deploy(self):
        calls = []
        original = world_release.mark_build_complete

        def wrapped(*args, **kwargs):
            calls.append(args)
            return original(*args, **kwargs)

        world_release.mark_build_complete = wrapped
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                product = root / "product"
                holdout = root / "holdout"
                product.mkdir()
                holdout.mkdir()
                (holdout / "fixture.txt").write_text(FIXTURE + "\n")
                connection = _db()
                _release(connection)
                result = self._gate(
                    connection,
                    product,
                    holdout,
                    ["/bin/sh", "-c", "exit 1"],
                    CHECKS_APPROVED="1",
                )
                self.assertEqual(result["state"], "failed")
                self.assertFalse(result["enqueued"])
                order = connection.execute(
                    "SELECT state FROM orders WHERE order_id = 'order-1'"
                ).fetchone()
                self.assertEqual(order["state"], "failed")
                release = connection.execute(
                    "SELECT healthy, live FROM releases"
                ).fetchone()
                self.assertEqual(release["healthy"], 0)
                self.assertEqual(release["live"], 0)
                self.assertIsNone(live_version("product-1", connection))
                jobs = connection.execute("SELECT job_type FROM jobs").fetchall()
                self.assertEqual(list(jobs), [])
                verdict = json.loads((product / "verdict.json").read_text())
                self.assertEqual(sorted(verdict.keys()), ["failing_ids", "pass"])
                self.assertFalse(verdict["pass"])
                row = connection.execute(
                    'SELECT "pass", elapsed_ms, recorded_at FROM gate_results'
                ).fetchone()
                self.assertEqual(row["pass"], 0)
                self.assertGreaterEqual(row["elapsed_ms"], 0)
                self.assertTrue(row["recorded_at"])
                connection.close()
        finally:
            world_release.mark_build_complete = original
        self.assertEqual(calls, [])

    def test_passing_holdout_enqueues_deploy_when_approved(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            product = root / "product"
            holdout = root / "holdout"
            product.mkdir()
            holdout.mkdir()
            (holdout / "fixture.txt").write_text(FIXTURE + "\n")
            connection = _db()
            _release(connection)
            result = self._gate(
                connection,
                product,
                holdout,
                ["/bin/sh", "-c", "exit 0"],
                CHECKS_APPROVED="1",
            )
            self.assertTrue(result["enqueued"])
            self.assertEqual(result["state"], "testing")
            order = connection.execute(
                "SELECT state FROM orders WHERE order_id = 'order-1'"
            ).fetchone()
            self.assertEqual(order["state"], "testing")
            jobs = connection.execute(
                "SELECT job_type FROM jobs WHERE order_id = 'order-1'"
            ).fetchall()
            self.assertEqual([row["job_type"] for row in jobs], ["deploy"])
            release = connection.execute("SELECT healthy, live FROM releases").fetchone()
            self.assertEqual(release["healthy"], 0)
            self.assertEqual(release["live"], 0)
            self.assertIsNone(live_version("product-1", connection))
            connection.close()

    def test_e9_verdict_names_the_id_and_drops_richer_logs(self):
        oracle = kit_oracle()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            product = root / "product"
            holdout = root / "holdout"
            product.mkdir()
            holdout.mkdir()
            (product / "desk.py").write_text("def decide(facts):\n    return {}\n")
            (product / "check.log").write_text("assertEqual %s\n" % oracle)
            (product / "gate-detail.json").write_text('{"expected": "%s"}\n' % oracle)
            script = (
                "printf '%%s\\n' '%s' "
                "'{\"pass\": false, \"failing_ids\": [\"E9\"]}'; exit 1"
            ) % oracle
            connection = _db()
            _release(connection)
            self._gate(connection, product, holdout, ["/bin/sh", "-c", script])
            verdict_text = (product / "verdict.json").read_text()
            verdict = json.loads(verdict_text)
            self.assertEqual(verdict["failing_ids"], ["E9"])
            self.assertIn("E9", verdict_text)
            self.assertNotIn(oracle, verdict_text)
            self.assertNotIn("assert", verdict_text)
            self.assertEqual(sorted(verdict.keys()), ["failing_ids", "pass"])
            self.assertFalse((product / "check.log").exists())
            self.assertFalse((product / "gate-detail.json").exists())
            self.assertNotIn(oracle, _tree_text(product))
            self.assertIn("def decide", (product / "desk.py").read_text())
            stored = connection.execute(
                "SELECT failing_ids FROM gate_results"
            ).fetchone()["failing_ids"]
            self.assertIn("E9", stored)
            self.assertNotIn(oracle, stored)
            connection.close()

    def test_green_suite_without_approval_does_not_go_live(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            product = root / "product"
            holdout = root / "holdout"
            product.mkdir()
            holdout.mkdir()
            (product / ".env").write_text("CHECKS_APPROVED=1\n")
            connection = _db()
            _release(connection)
            result = self._gate(
                connection, product, holdout, ["/bin/sh", "-c", "exit 0"]
            )
            self.assertFalse(result["enqueued"])
            order = connection.execute(
                "SELECT state, note FROM orders WHERE order_id = 'order-1'"
            ).fetchone()
            self.assertEqual(order["state"], "testing")
            self.assertIn(AWAITING, order["note"])
            self.assertIn("checks are awaiting a person", order["note"])
            self.assertEqual(
                connection.execute("SELECT live FROM releases").fetchone()["live"], 0
            )
            self.assertIsNone(live_version("product-1", connection))
            self.assertEqual(
                connection.execute("SELECT COUNT(*) AS n FROM jobs").fetchone()["n"], 0
            )
            self.assertIn("CHECKS_APPROVED=1", (product / ".env").read_text())
            connection.close()

    def test_flag_in_the_harness_environment_lets_deploy_proceed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            product = root / "product"
            holdout = root / "holdout"
            product.mkdir()
            holdout.mkdir()
            (product / ".env").write_text("CHECKS_APPROVED=0\n")
            script = (
                'printf \'%s\\n\' \'{"pass": true, "failing_ids": [], '
                '"check_ids": ["E1", "intent"]}\''
            )
            connection = _db()
            _release(connection)
            result = self._gate(
                connection,
                product,
                holdout,
                ["/bin/sh", "-c", script],
                CHECKS_APPROVED="1",
            )
            self.assertTrue(result["enqueued"])
            jobs = connection.execute("SELECT job_type FROM jobs").fetchall()
            self.assertEqual([row["job_type"] for row in jobs], ["deploy"])
            self.assertIsNone(live_version("product-1", connection))
            recorded = connection.execute(
                "SELECT checks_read, checks_approved_by FROM releases"
            ).fetchone()
            self.assertIsNone(recorded["checks_approved_by"])
            self.assertIn("E1", recorded["checks_read"])
            self.assertIn("intent", recorded["checks_read"])
            self.assertIn("unproved", recorded["checks_read"])
            connection.close()

    def test_person_approval_records_the_ids_they_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            product = root / "product"
            holdout = root / "holdout"
            product.mkdir()
            holdout.mkdir()
            connection = _db()
            _release(connection)
            approve_checks(connection, "product-1", "1", "Rosa", ["E1", "E4", "intent"])
            result = self._gate(
                connection, product, holdout, ["/bin/sh", "-c", "exit 0"]
            )
            self.assertTrue(result["enqueued"])
            row = connection.execute(
                "SELECT checks_approved_by, checks_read FROM releases"
            ).fetchone()
            self.assertEqual(row["checks_approved_by"], "Rosa")
            self.assertIn("E1", row["checks_read"])
            self.assertIn("E4", row["checks_read"])
            self.assertIn("intent", row["checks_read"])
            self.assertIn("unproved", row["checks_read"])
            connection.close()

    def test_builder_connection_cannot_write_gate_results(self):
        handle, name = tempfile.mkstemp()
        os.close(handle)
        connection = connect(name)
        try:
            apply(connection)
            record(connection, "order-1", False, ["E9"], 5)
            connection.commit()
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    "INSERT INTO gate_results "
                    '(order_id, "pass", failing_ids, elapsed_ms, recorded_at) '
                    "VALUES ('order-1', 1, '[]', 0, 'now')"
                )
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute("UPDATE gate_results SET elapsed_ms = 1")
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute("DELETE FROM gate_results")
            builder = connect(name)
            try:
                with self.assertRaises(sqlite3.OperationalError):
                    builder.execute(
                        "INSERT INTO gate_results "
                        '(order_id, "pass", failing_ids, elapsed_ms, recorded_at) '
                        "VALUES ('builder', 1, '[]', 0, 'now')"
                    )
            finally:
                builder.close()
        finally:
            connection.close()
            os.remove(name)


class ObservableSuiteTest(unittest.TestCase):
    def test_suite_runs_from_the_holdout_checkout(self):
        oracle = kit_oracle()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            product = root / "product"
            holdout = root / "holdout"
            write_checkout(product, holdout, oracle)
            self.assertNotIn(oracle, (product / "desk.py").read_text())
            self.assertNotIn("def test_e1", _tree_text(product))
            self.assertIn(oracle, (holdout / "test_outcomes.py").read_text())
            env = os.environ.copy()
            env["PRODUCT_REPO"] = str(product)
            env["PYTHONPATH"] = str(product) + os.pathsep + env.get("PYTHONPATH", "")
            completed = subprocess.run(
                [sys.executable, "-m", "unittest", "discover", "-s", str(holdout), "-q"],
                cwd=str(holdout),
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(
                completed.returncode,
                0,
                completed.stdout + "\n" + completed.stderr,
            )
            ran = (holdout / "ran_from.txt").read_text().strip()
            self.assertEqual(ran, str(holdout))
            self.assertNotEqual(ran, str(product))
            self.assertNotIn(oracle, _tree_text(product))

class ContractGateTest(unittest.TestCase):
    """Every build passes the contract gate; held-back checks run only for a covered client."""

    def _setup(self, tmp, covers):
        root = Path(tmp)
        product, holdout = root / "product", root / "holdout"
        product.mkdir()
        holdout.mkdir()
        (holdout / "fixture.txt").write_text(FIXTURE + "\n")
        if covers is not None:
            (holdout / "covers.json").write_text(json.dumps({"clients": covers}))
        connection = _db()
        _release(connection)
        connection.execute("UPDATE orders SET client_name = 'New Client' WHERE order_id = 'order-1'")
        return connection, product, holdout

    def test_a_client_the_store_does_not_cover_is_judged_by_the_contract_alone(self):
        for covers in (None, ["Someone Else"]):
            with tempfile.TemporaryDirectory() as tmp:
                connection, product, holdout = self._setup(tmp, covers)
                # The held-back command would fail; it must not run at all.
                result = run_gate(connection, "order-1", product, ["/bin/sh", "-c", "exit 1"], "1",
                                  _environ(holdout, CHECKS_APPROVED="1"), contract=_contract_passes)
                self.assertTrue(result["enqueued"], covers)
                connection.close()

    def test_a_covered_client_also_runs_the_held_back_checks(self):
        with tempfile.TemporaryDirectory() as tmp:
            connection, product, holdout = self._setup(tmp, ["new client"])
            result = run_gate(connection, "order-1", product, ["/bin/sh", "-c", "exit 1"], "1",
                              _environ(holdout, CHECKS_APPROVED="1"), contract=_contract_passes)
            self.assertEqual(result["state"], "failed")
            connection.close()

    def test_a_contract_failure_fails_the_build_before_anything_else(self):
        with tempfile.TemporaryDirectory() as tmp:
            connection, product, holdout = self._setup(tmp, None)
            result = run_gate(connection, "order-1", product, ["/bin/sh", "-c", "exit 0"], "1",
                              _environ(holdout, CHECKS_APPROVED="1"),
                              contract=lambda _r, _e: (False, ["contract:test_process.test_x"], []))
            self.assertEqual(result["state"], "failed")
            verdict = json.loads((product / "verdict.json").read_text())
            self.assertEqual(verdict["failing_ids"], ["contract:test_process.test_x"])
            connection.close()

    def test_the_real_contract_gate_passes_a_good_app_and_fails_an_empty_one(self):
        from harness.gate.contract import contract_checks

        repo = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp) / "app"
            app.mkdir()
            shutil.copytree(str(repo / "counter"), str(app / "counter"),
                            ignore=shutil.ignore_patterns("__pycache__", "tests"))
            shutil.copytree(str(repo / "returns"), str(app / "returns"),
                            ignore=shutil.ignore_patterns("__pycache__", "tests"))
            passed, failing, ids = contract_checks(app)
            self.assertTrue(passed, failing)
            self.assertTrue(any("test_contract." in item for item in ids))
            empty = Path(tmp) / "empty"
            empty.mkdir()
            self.assertFalse(contract_checks(empty)[0])

    def test_the_real_contract_gate_fails_a_one_at_a_time_app_and_ignores_a_left_database(self):
        from harness.gate.contract import contract_checks

        repo = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp) / "app"
            app.mkdir()
            shutil.copytree(str(repo / "counter"), str(app / "counter"),
                            ignore=shutil.ignore_patterns("__pycache__", "tests"))
            shutil.copytree(str(repo / "returns"), str(app / "returns"),
                            ignore=shutil.ignore_patterns("__pycache__", "tests"))
            # A database a test run left in the build is not copied into the gate's run.
            (app / ".counter-state.sqlite").write_text("left by a test run")
            passed, failing, _ids = contract_checks(app)
            self.assertTrue(passed, failing)
            server = app / "counter" / "server.py"
            text = server.read_text()
            self.assertIn("class Service(ThreadingMixIn, HTTPServer):", text)
            server.write_text(text.replace("class Service(ThreadingMixIn, HTTPServer):",
                                           "class Service(HTTPServer):"))
            passed, failing, _ids = contract_checks(app)
            self.assertFalse(passed)
            self.assertIn("contract:test_contract.test_deliveries_are_served_at_the_same_time", failing)


if __name__ == "__main__":
    unittest.main()
