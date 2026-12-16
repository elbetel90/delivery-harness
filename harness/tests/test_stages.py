import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from harness.export import export_run
from harness.migrate import apply, connect
from harness.stages.adapter import StageTimeout, execute_stage
from harness.stages.commit import CommitRejected, commit_argv, commit_message, stage_commit
from harness.stages.costs import cost_by_release, cost_by_stage, cost_for_request
from harness.stages.plugin import (
    SWITCH_RULE,
    WRITE_MULTIPLIER,
    evaluate_session,
    first_decision,
    warm_session,
)
from harness.stages.repos import (
    LocalRepoHost,
    PersonalToken,
    create_product_repo,
    select_host,
)
from harness.stages.sequence import run_build

ROOT = Path(__file__).resolve().parents[2]
PLUGIN = Path.home() / "projs/10-academy/routed-harness/policy"


def _database():
    handle, path = tempfile.mkstemp(suffix=".sqlite")
    os.close(handle)
    connection = connect(path)
    apply(connection)
    return connection, path


def _building(connection, token="factory-token-value"):
    connection.execute(
        "INSERT INTO runs (run_id, factory_token, app_token) VALUES (?, ?, ?)",
        ("run-1", token, "app-token-value"),
    )
    connection.execute(
        "INSERT INTO products (product_id, client_name) VALUES ('product-1', 'Example')",
    )
    connection.execute(
        "INSERT INTO orders (order_id, run_id, product_id, state) "
        "VALUES ('order-1', 'run-1', 'product-1', 'building')",
    )
    connection.execute(
        "UPDATE products SET current_mold_version = '1' WHERE product_id = 'product-1'"
    )
    rules = "Windows follow the answered day count. " + token
    connection.execute(
        "INSERT INTO mold_versions ("
        "product_id, version, rules, services, success_measures, decisions, answers"
        ") VALUES ('product-1', '1', ?, 'services', 'success', '[]', ?)",
        (rules, json.dumps([{"persona": "ivy", "question": "Window?",
                             "answer": "Thirty days, and " + token}])),
    )


def _ok(stage):
    return {
        "outcome": "0",
        "tokens": 1,
        "cost": Decimal("0"),
        "time": "1ms",
        "commit": "c-" + stage,
        "harness": "shell",
        "model": "local",
    }


class StageSequenceTest(unittest.TestCase):
    def test_four_successes_leave_building_in_order(self):
        connection, path = _database()
        calls = []

        def adapter(context):
            calls.append(context["stage"])
            self.assertIn("Windows follow the answered day count.", context["prompt"])
            self.assertNotIn("factory-token-value", context["prompt"])
            return _ok(context["stage"])

        try:
            _building(connection)
            result = run_build(connection, "order-1", adapter)
            self.assertEqual(result["state"], "testing")
            self.assertEqual(calls, ["analyse", "plan", "implement", "evaluate"])
            rows = connection.execute(
                "SELECT stage FROM stage_runs ORDER BY id"
            ).fetchall()
            self.assertEqual(
                [row["stage"] for row in rows],
                ["analyse", "plan", "implement", "evaluate"],
            )
            state = connection.execute(
                "SELECT state FROM orders WHERE order_id = 'order-1'"
            ).fetchone()["state"]
            self.assertEqual(state, "testing")
        finally:
            connection.close()
            os.unlink(path)

    def test_failed_implement_does_not_evaluate(self):
        connection, path = _database()
        calls = []

        def adapter(context):
            calls.append(context["stage"])
            if context["stage"] == "implement":
                failed = _ok(context["stage"])
                failed["outcome"] = "1"
                return failed
            return _ok(context["stage"])

        try:
            _building(connection)
            result = run_build(connection, "order-1", adapter)
            self.assertEqual(result["state"], "failed")
            self.assertEqual(calls, ["analyse", "plan", "implement"])
            self.assertNotIn("evaluate", calls)
            state = connection.execute(
                "SELECT state FROM orders WHERE order_id = 'order-1'"
            ).fetchone()["state"]
            self.assertEqual(state, "failed")
        finally:
            connection.close()
            os.unlink(path)

    def test_an_inserted_stage_name_needs_no_migration(self):
        connection, path = _database()

        def adapter(context):
            return _ok(context["stage"])

        try:
            _building(connection)
            run_build(connection, "order-1", adapter, stages=("analyse", "review"))
            rows = connection.execute(
                "SELECT stage FROM stage_runs ORDER BY id"
            ).fetchall()
            self.assertEqual([row["stage"] for row in rows], ["analyse", "review"])
        finally:
            connection.close()
            os.unlink(path)


class IssueHost(object):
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


class IssuePerStageTest(unittest.TestCase):
    def test_analyse_opens_an_issue_on_the_stage_context(self):
        connection, path = _database()
        host = IssueHost()
        seen = {}

        def adapter(context):
            seen.setdefault(context["stage"], context["issue_id"])
            return _ok(context["stage"])

        try:
            _building(connection)
            run_build(connection, "order-1", adapter, issue_host=host)
            self.assertEqual(seen["analyse"], "1")
            self.assertEqual(host.issues[0]["title"], "product-1 analyse run-1")
            self.assertNotIn("factory-token-value", host.issues[0]["body"])
            self.assertIn("Windows follow the answered day count.", host.issues[0]["body"])
        finally:
            connection.close()
            os.unlink(path)


class AdapterTest(unittest.TestCase):
    def test_shell_command_records_tokens_and_strips_secrets(self):
        connection, path = _database()
        work = tempfile.mkdtemp()
        checkout = Path(work) / "checkout"
        checkout.mkdir()
        report = Path(work) / "env.txt"
        stub = Path(work) / "stub.py"
        stub.write_text(
            "import os, sys\n"
            "lines = [os.getcwd()]\n"
            "for key in sorted(os.environ):\n"
            "    lines.append(key + '=' + os.environ[key])\n"
            "open(sys.argv[1], 'w').write('\\n'.join(lines))\n"
            "print('TOKENS=10')\n"
            "print('COST=0')\n"
        )
        environ = {
            "PATH": os.environ.get("PATH", ""),
            "HARNESS_BUILD_CMD": "%s %s %s" % (sys.executable, stub, report),
            "HARNESS_LOCAL_MODEL": "operator-model",
            "FACTORY_TOKEN": "factory-token-value",
            "APP_TOKEN": "app-token-value",
            "REGISTRATION_SECRET": "registration-secret-value",
            "HOLDOUT_READ_URL": "https://holdout.example/git",
            "ROUTE_APPLY": "1",
        }
        try:
            _building(connection)
            result = execute_stage(
                connection, "product-1", "implement", checkout, environ
            )
            self.assertEqual(result["ledger"]["tokens"], 10)
            self.assertEqual(result["ledger"]["cost"], "0")
            self.assertEqual(result["ledger"]["harness"], "shell")
            self.assertEqual(result["ledger"]["model"], "operator-model")
            text = report.read_text()
            self.assertIn(str(checkout.resolve()), text)
            for secret in (
                "FACTORY_TOKEN",
                "APP_TOKEN",
                "REGISTRATION_SECRET",
                "HOLDOUT_READ_URL",
                "factory-token-value",
                "ROUTE_APPLY",
            ):
                self.assertNotIn(secret, text)
            self.assertNotIn(str(ROOT), text.splitlines()[0])
        finally:
            connection.close()
            os.unlink(path)

    def test_a_stuck_child_times_out(self):
        connection, path = _database()
        checkout = Path(tempfile.mkdtemp())
        environ = {
            "PATH": os.environ.get("PATH", ""),
            "HARNESS_BUILD_CMD": "%s -c 'import time; time.sleep(30)'" % sys.executable,
        }
        try:
            _building(connection)
            with self.assertRaises(StageTimeout):
                execute_stage(
                    connection,
                    "product-1",
                    "implement",
                    checkout,
                    environ,
                    timeout=0.2,
                )
        finally:
            connection.close()
            os.unlink(path)

    def test_a_grandchild_holding_the_pipes_does_not_outlive_the_timeout(self):
        connection, path = _database()
        checkout = Path(tempfile.mkdtemp())
        script = checkout / "spawn.py"
        script.write_text(
            "import subprocess, sys, time\n"
            "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
            "time.sleep(60)\n"
        )
        environ = {
            "PATH": os.environ.get("PATH", ""),
            "HARNESS_BUILD_CMD": "%s %s" % (sys.executable, script),
        }
        started = time.time()
        try:
            _building(connection)
            with self.assertRaises(StageTimeout):
                execute_stage(connection, "product-1", "implement", checkout, environ, timeout=0.5)
        finally:
            connection.close()
            os.unlink(path)
        self.assertLess(time.time() - started, 15)

    def test_a_child_that_reads_stdin_gets_end_of_file(self):
        connection, path = _database()
        checkout = Path(tempfile.mkdtemp())
        environ = {
            "PATH": os.environ.get("PATH", ""),
            "HARNESS_BUILD_CMD": "%s -c 'import sys; sys.stdin.read()'" % sys.executable,
        }
        started = time.time()
        try:
            _building(connection)
            execute_stage(connection, "product-1", "implement", checkout, environ, timeout=10)
        finally:
            connection.close()
            os.unlink(path)
        self.assertLess(time.time() - started, 5)

    def test_pi_trusts_the_applied_trial_line(self):
        connection, path = _database()
        work = Path(tempfile.mkdtemp())
        checkout = work / "checkout"
        checkout.mkdir()
        plugin = work / "policy"
        plugin.mkdir()
        script = work / "pi"
        args_file = work / "args.txt"
        env_file = work / "route.txt"
        tier_file = work / "tier.txt"
        engine_file = work / "engine.txt"
        script.write_text(
            "#!/bin/sh\n"
            "printf '%s\\n' \"$@\" > \"$STUB_ARGS\"\n"
            "printf '%s' \"$ROUTE_APPLY\" > \"$STUB_ENV\"\n"
            "if [ -n \"$ROUTE_STAGE_TIER\" ]; then echo set; else echo unset; fi > \"$STUB_TIER\"\n"
            "if [ -n \"$ROUTE_ENGINE\" ]; then echo set; else echo unset; fi > \"$STUB_ENGINE\"\n"
            "mkdir -p \"$ROUTED_HARNESS_POLICY/trials\"\n"
            "printf '%s\\n' "
            "'{\"applyModel\":true,\"applyError\":null,\"tier\":\"tier_3\","
            "\"rule\":\"suggestion\",\"effort\":\"low\",\"input_tokens\":3,"
            "\"output_tokens\":1,\"cost\":\"0.25\"}' "
            "> \"$ROUTED_HARNESS_POLICY/trials/$ROUTE_TRIAL.jsonl\"\n"
            "echo TOKENS=4\n"
            "echo COST=0.10\n"
        )
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
        prompt = "Read mold.json. Build the product in this directory."
        environ = {
            "PATH": os.environ.get("PATH", ""),
            "HARNESS_PI": str(script),
            "STUB_ARGS": str(args_file),
            "STUB_ENV": str(env_file),
            "STUB_TIER": str(tier_file),
            "STUB_ENGINE": str(engine_file),
            "FACTORY_TOKEN": "factory-token-value",
            "ROUTE_STAGE_TIER": "tier_1",
            "ROUTE_ENGINE": "rules",
        }
        try:
            _building(connection)
            result = execute_stage(
                connection,
                "product-1",
                "implement",
                checkout,
                environ,
                plugin_dir=plugin,
                prompt=prompt,
            )
            self.assertEqual(result["ledger"]["harness"], "pi")
            self.assertEqual(result["ledger"]["model"], "tier_3")
            self.assertEqual(result["ledger"]["cost"], "0.25")
            self.assertEqual(result["ledger"]["tokens"], 4)
            args = args_file.read_text()
            self.assertIn("--extension", args)
            self.assertIn("extension.mjs", args)
            self.assertIn("--provider", args)
            self.assertIn("openrouter", args)
            self.assertIn("--model", args)
            self.assertIn("nvidia/nemotron-3-ultra-550b-a55b:free", args)
            self.assertIn("--no-session", args)
            self.assertIn("--print", args)
            self.assertIn(prompt, args)
            self.assertNotIn("ROUTE_STAGE_TIER", args)
            self.assertEqual(env_file.read_text(), "1")
            self.assertEqual(tier_file.read_text().strip(), "unset")
            self.assertEqual(engine_file.read_text().strip(), "unset")
            line = json.loads(
                connection.execute("SELECT line FROM stage_evidence").fetchone()["line"]
            )
            self.assertEqual(line["tier"], "tier_3")
            self.assertEqual(line["rule"], "suggestion")
            self.assertEqual(line["tokens"], 4)
            self.assertNotIn("15000", json.dumps(line))
            self.assertNotIn("factory-token-value", args)
        finally:
            connection.close()
            os.unlink(path)


class GatewayHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        self.rfile.read(length)
        self.server.seen.append(self.headers.get("Authorization"))
        self.send_response(204)
        self.end_headers()

    def log_message(self, fmt, *args):
        return


class GatewayTest(unittest.TestCase):
    def test_no_gateway_does_not_call_an_address(self):
        connection, path = _database()
        server, thread = self._server()
        checkout = Path(tempfile.mkdtemp())
        stub = self._stub(checkout)
        environ = {
            "PATH": os.environ.get("PATH", ""),
            "HARNESS_BUILD_CMD": "%s %s" % (sys.executable, stub),
            "HARNESS_LOCAL_MODEL": "operator-model",
        }
        try:
            _building(connection)
            result = execute_stage(
                connection, "product-1", "analyse", checkout, environ
            )
            self.assertEqual(server.seen, [])
            self.assertEqual(result["ledger"]["model"], "operator-model")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
            connection.close()
            os.unlink(path)

    def test_gateway_is_called_and_the_key_stays_out_of_the_ledger(self):
        connection, path = _database()
        server, thread = self._server()
        checkout = Path(tempfile.mkdtemp())
        stub = self._stub(checkout)
        key = "gateway-key-value"
        address = "http://127.0.0.1:%s/" % server.server_address[1]
        environ = {
            "PATH": os.environ.get("PATH", ""),
            "HARNESS_BUILD_CMD": "%s %s" % (sys.executable, stub),
            "MODEL_GATEWAY_ADDRESS": address,
            "MODEL_GATEWAY_KEY": key,
        }
        try:
            _building(connection)
            execute_stage(connection, "product-1", "analyse", checkout, environ)
            self.assertEqual(server.seen, ["Bearer " + key])
            blob = " ".join(
                str(value)
                for row in connection.execute("SELECT * FROM stage_runs")
                for value in tuple(row)
            )
            self.assertNotIn(key, blob)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
            connection.close()
            os.unlink(path)

    def _server(self):
        server = HTTPServer(("127.0.0.1", 0), GatewayHandler)
        server.seen = []
        thread = threading.Thread(target=server.serve_forever)
        thread.daemon = True
        thread.start()
        return server, thread

    def _stub(self, checkout):
        stub = checkout / "stub.py"
        stub.write_text("print('TOKENS=1')\nprint('COST=0.25')\n")
        return stub


class PluginStageTest(unittest.TestCase):
    def setUp(self):
        if not (PLUGIN / "evaluate.mjs").is_file():
            self.skipTest("pinned plugin is not on this machine")

    def test_plugin_file_covers_three_thousand_versus_fifteen_thousand(self):
        completed = subprocess.run(
            ["node", "--test", str(PLUGIN / "evaluate.test.mjs")],
            cwd=str(PLUGIN),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        policy = (PLUGIN / "policy.yaml").read_text()
        self.assertIn("write_multiplier: %s" % WRITE_MULTIPLIER, policy)
        self.assertEqual(WRITE_MULTIPLIER, "1.25")

    def test_fresh_assignment_is_not_undone(self):
        decision = first_decision(PLUGIN, "tier_3", ticket_text="use the cheap model")
        self.assertEqual(decision["tier"], "tier_3")
        self.assertNotEqual(decision["rule"], SWITCH_RULE)
        self.assertIs(decision["fromSuggestion"], False)
        stayed = first_decision(PLUGIN, "tier_1", ticket_text="use the cheap model")
        self.assertEqual(stayed["tier"], "tier_1")
        named = first_decision(
            PLUGIN, "tier_1", ticket_text="documentation cheap model tier_3"
        )
        self.assertEqual(named["tier"], "tier_1")

    def test_warm_switch_is_refused_at_the_published_multiplier(self):
        decision = evaluate_session(PLUGIN, warm_session())
        self.assertEqual(decision["tier"], "tier_1")
        self.assertEqual(decision["rule"], SWITCH_RULE)
        self.assertEqual(decision["stay"], 3000)
        self.assertEqual(decision["switch"], 15000)

    def test_payments_path_returns_tier_1(self):
        decision = first_decision(
            PLUGIN, "tier_3", tool_paths=["payments/settle.py"]
        )
        self.assertEqual(decision["tier"], "tier_1")
        self.assertIn(decision["effort"], ("default", "high"))

class ProductRepoTest(unittest.TestCase):
    def test_a_new_product_gets_a_repo_url(self):
        connection, path = _database()
        root = Path(tempfile.mkdtemp())
        try:
            connection.execute(
                "INSERT INTO products (product_id, client_name) VALUES ('product-1', 'Example')"
            )
            host = LocalRepoHost(root)
            url = create_product_repo(connection, "product-1", host)
            stored = connection.execute(
                "SELECT repo_url FROM products WHERE product_id = 'product-1'"
            ).fetchone()["repo_url"]
            self.assertEqual(stored, url)
            self.assertTrue(host.git_dir("product-1").joinpath("HEAD").is_file())
            self.assertIsInstance(select_host({}, root), LocalRepoHost)
        finally:
            connection.close()
            os.unlink(path)

    def test_a_personal_token_in_git_config_fails(self):
        git_dir = Path(tempfile.mkdtemp()) / "product.git"
        subprocess.run(
            ["git", "init", "--bare", str(git_dir)],
            check=True,
            capture_output=True,
            text=True,
        )
        subprocess.run(
            [
                "git",
                "--git-dir",
                str(git_dir),
                "config",
                "--local",
                "credential.helper",
                "ghp_personalToken123",
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        from harness.stages.repos import check_repo

        with self.assertRaises(PersonalToken):
            check_repo(git_dir)


class CommitTrailerTest(unittest.TestCase):
    def test_a_message_without_run_does_not_commit(self):
        repo = self._repo()
        (repo / "note.txt").write_text("change\n")
        subprocess.run(["git", "-C", str(repo), "add", "note.txt"], check=True)
        before = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        with self.assertRaises(CommitRejected):
            commit_message(repo, "ship the stage\n\nIssue: 4\n")
        after = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        self.assertEqual(before, after)

    def test_an_empty_stage_says_nothing_to_commit(self):
        repo = self._repo()
        with self.assertRaises(CommitRejected) as caught:
            stage_commit(repo, "record plan", "4", "run-1")
        self.assertIn("nothing", str(caught.exception))

    def test_both_trailers_appear_in_git_log(self):
        repo = self._repo()
        (repo / "note.txt").write_text("change\n")
        subprocess.run(["git", "-C", str(repo), "add", "note.txt"], check=True)
        message = "ship the stage\n\nIssue: 4\nRun: run-1\n"
        self.assertNotIn("--no-verify", commit_argv(repo, message))
        commit_message(repo, message)
        log = subprocess.run(
            ["git", "-C", str(repo), "log", "-1", "--format=%B"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        self.assertIn("Issue: 4", log)
        self.assertIn("Run: run-1", log)
        (repo / "again.txt").write_text("again\n")
        subprocess.run(["git", "-C", str(repo), "add", "again.txt"], check=True)
        stage_commit(repo, "second", "9", "run-9")
        again = subprocess.run(
            ["git", "-C", str(repo), "log", "-1", "--format=%B"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        self.assertIn("Issue: 9", again)
        self.assertIn("Run: run-9", again)

    def _repo(self):
        repo = Path(tempfile.mkdtemp())
        subprocess.run(["git", "init"], cwd=str(repo), check=True, capture_output=True)
        subprocess.run(
            ["git", "-C", str(repo), "config", "user.email", "stage@example.com"],
            check=True,
        )
        subprocess.run(
            ["git", "-C", str(repo), "config", "user.name", "Stage"],
            check=True,
        )
        (repo / "README").write_text("one\n")
        subprocess.run(["git", "-C", str(repo), "add", "README"], check=True)
        subprocess.run(
            ["git", "-C", str(repo), "commit", "-m", "initial"],
            check=True,
            capture_output=True,
        )
        return repo


class CostQueryTest(unittest.TestCase):
    def test_stage_release_and_request_totals_match_the_rows(self):
        connection, path = _database()
        try:
            connection.execute(
                "INSERT INTO runs (run_id) VALUES ('run-1')"
            )
            connection.execute(
                "INSERT INTO products (product_id, client_name) VALUES ('product-1', 'Example')"
            )
            connection.execute(
                "INSERT INTO orders (order_id, run_id, product_id, state) "
                "VALUES ('order-1', 'run-1', 'product-1', 'building')"
            )
            connection.execute(
                "INSERT INTO stage_runs ("
                "product_id, stage, harness, model, tokens, cost, time, outcome, \"commit\""
                ") VALUES ('product-1', 'analyse', 'shell', 'local', 1, '1.50', '1ms', '0', 'abc')"
            )
            connection.execute(
                "INSERT INTO stage_runs ("
                "product_id, stage, harness, model, tokens, cost, time, outcome, \"commit\""
                ") VALUES ('product-1', 'implement', 'shell', 'local', 2, '2.50', '1ms', '0', 'abc')"
            )
            connection.execute(
                "INSERT INTO releases (product_id, version, repo_url, commit_sha, live) "
                "VALUES ('product-1', '1', 'file:///tmp/product.git', 'abc', 1)"
            )
            connection.execute(
                "INSERT INTO deliveries (product_id, request_id, model_cost) "
                "VALUES ('product-1', 'req-1', '0.40')"
            )
            self.assertEqual(
                cost_by_stage(connection, "product-1"),
                {"analyse": "1.50", "implement": "2.50"},
            )
            self.assertEqual(cost_by_release(connection, "product-1", "abc"), "4.00")
            self.assertEqual(cost_for_request(connection, "req-1"), "0.40")
            directory = Path(tempfile.mkdtemp())
            export_run("run-1", connection, directory)
            document = json.loads((directory / "run-1" / "evidence.json").read_text())
            self.assertEqual(document["costs"]["by_stage"]["product-1"]["analyse"], "1.50")
            self.assertEqual(document["costs"]["by_release"]["product-1"]["abc"], "4.00")
            self.assertEqual(document["costs"]["by_request"]["req-1"], "0.40")
        finally:
            connection.close()
            os.unlink(path)
