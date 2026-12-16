"""A product build checks out its own repo and commits each stage."""

import base64
import json
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

from harness.discovery.prepare import install_catalog_mold
from harness.stages.github_app import sign_app_jwt
from harness.stages.product import REPO, build_product, examples_pass, main
from harness.stages.repos import GitHubAppHost, LocalRepoHost, full_name, select_host
from harness.tests.test_stages import _building, _database


class ProductBuildTest(unittest.TestCase):
    def test_a_failing_tree_is_not_replaced_with_the_known_app(self):
        connection, path = _database()
        host_root = Path(tempfile.mkdtemp())
        work = Path(tempfile.mkdtemp())
        args = work / "args.txt"
        stub = self._stub(work, args)
        plugin = work / "policy"
        plugin.mkdir()
        host = LocalRepoHost(host_root)
        environ = self._environ(stub, args)
        try:
            _building(connection)
            result = build_product(
                connection,
                "order-1",
                host,
                work,
                environ=environ,
                checker=self._has_pipeline,
                timeout=30,
                plugin_dir=plugin,
            )
            self.assertEqual(result["state"], "failed")
            self.assertEqual(result["stopped"], "implement")
            self.assertFalse(result["fallback"])
            checkout = Path(result["checkout"])
            self.assertTrue(str(checkout).startswith(str(work.resolve())))
            self.assertNotEqual(checkout, REPO)
            self.assertFalse((checkout / "counter" / "pipeline.py").is_file())
            self.assertFalse((checkout / "returns" / "decide.py").is_file())
            mold = json.loads((checkout / "mold.json").read_text())
            self.assertIn("Windows follow the answered day count.", mold["rules"])
            self.assertNotIn("factory-token-value", mold["rules"])
            self.assertEqual(mold["answers"][0]["persona"], "ivy")
            self.assertIn("Thirty days", mold["answers"][0]["answer"])
            self.assertNotIn("factory-token-value", json.dumps(mold["answers"]))
            recorded = args.read_text()
            self.assertIn(
                "Implement the Python packages named counter and returns",
                recorded,
            )
            self.assertNotIn("Windows follow the answered day count.", recorded)
            self.assertNotIn("factory-token-value", recorded)
            self.assertIn("--print", recorded)
            self.assertNotIn("ROUTE_STAGE_TIER", recorded)
            log = self._log(checkout)
            self.assertIn("Issue: 1", log)
            self.assertIn("Run: run-1", log)
            self.assertNotIn("factory-token-value", log)
            bare = subprocess.run(
                ["git", "--git-dir", str(host.git_dir("product-1")), "log", "-1", "--format=%B"],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertIn("Run: run-1", bare.stdout)
            again = LocalRepoHost(host_root)
            self.assertEqual(again.find_open("product-1 analyse run-1"), "1")
            self.assertIn(
                "Windows follow the answered day count.",
                (checkout / "issues" / "1.md").read_text(),
            )
            rows = connection.execute(
                "SELECT stage, harness FROM stage_runs ORDER BY id"
            ).fetchall()
            self.assertEqual(
                [row["stage"] for row in rows],
                ["analyse", "plan", "implement"],
            )
            harnesses = {row["stage"]: row["harness"] for row in rows}
            self.assertEqual(harnesses["implement"], "pi")
        finally:
            connection.close()
            os.unlink(path)

    def test_a_passing_tree_is_the_commit(self):
        connection, path = _database()
        host_root = Path(tempfile.mkdtemp())
        work = Path(tempfile.mkdtemp())
        args = work / "args.txt"
        stub = self._stub(work, args, write_marker=True)
        plugin = work / "policy"
        plugin.mkdir()
        try:
            _building(connection)
            result = build_product(
                connection,
                "order-1",
                LocalRepoHost(host_root),
                work,
                environ=self._environ(stub, args),
                checker=lambda dest: (Path(dest) / "from-pi.txt").is_file(),
                timeout=30,
                plugin_dir=plugin,
            )
            self.assertEqual(result["state"], "testing")
            self.assertFalse(result["fallback"])
            checkout = Path(result["checkout"])
            self.assertTrue((checkout / "from-pi.txt").is_file())
            self.assertFalse((checkout / "counter" / "pipeline.py").is_file())
            row = connection.execute(
                "SELECT harness FROM stage_runs WHERE stage = 'implement'"
            ).fetchone()
            self.assertEqual(row["harness"], "pi")
        finally:
            connection.close()
            os.unlink(path)

    def test_an_early_stage_failure_does_not_copy_the_app(self):
        connection, path = _database()
        work = Path(tempfile.mkdtemp())
        args = work / "args.txt"
        stub = self._stub(work, args)
        plugin = work / "policy"
        plugin.mkdir()
        environ = self._environ(stub, args)
        environ["FAIL_STAGE"] = "analyse"
        try:
            _building(connection)
            result = build_product(
                connection,
                "order-1",
                LocalRepoHost(Path(tempfile.mkdtemp())),
                work,
                environ=environ,
                checker=self._has_pipeline,
                timeout=30,
                plugin_dir=plugin,
            )
            self.assertEqual(result["state"], "failed")
            self.assertFalse(result["fallback"])
            checkout = Path(result["checkout"])
            self.assertTrue((checkout / "mold.json").is_file())
            self.assertFalse((checkout / "counter").exists())
        finally:
            connection.close()
            os.unlink(path)

    def test_a_work_directory_inside_the_harness_tree_is_refused(self):
        connection, path = _database()
        try:
            _building(connection)
            with self.assertRaises(ValueError):
                build_product(
                    connection,
                    "order-1",
                    LocalRepoHost(Path(tempfile.mkdtemp())),
                    REPO,
                    environ={"PATH": os.environ.get("PATH", "")},
                    checker=lambda dest: True,
                    timeout=5,
                )
        finally:
            connection.close()
            os.unlink(path)

    def test_catalog_mold_marks_every_decision_as_a_default(self):
        connection, path = _database()
        try:
            connection.execute(
                "INSERT INTO products (product_id, client_name) VALUES ('desk', 'Example')"
            )
            install_catalog_mold(connection, "desk")
            row = connection.execute(
                "SELECT rules, decisions, success_measures FROM mold_versions "
                "WHERE product_id = 'desk'"
            ).fetchone()
            self.assertIn("R1.", row["rules"])
            self.assertIn("70%", row["success_measures"])
            decisions = json.loads(row["decisions"])
            self.assertGreater(len(decisions), 10)
            self.assertTrue(all(item["is_default"] is True for item in decisions))
            answers = connection.execute(
                "SELECT answers FROM mold_versions WHERE product_id = 'desk'"
            ).fetchone()["answers"]
            self.assertIn("no person answered", answers)
        finally:
            connection.close()
            os.unlink(path)

    def test_known_app_examples_pass_from_a_checkout_copy(self):
        work = Path(tempfile.mkdtemp())
        from harness.stages.product import _copy_known_app

        _copy_known_app(REPO, work)
        self.assertTrue(examples_pass(work, timeout=120))

    def _has_pipeline(self, dest):
        return (Path(dest) / "counter" / "pipeline.py").is_file()

    def _environ(self, stub, args):
        return {
            "PATH": os.environ.get("PATH", ""),
            "HARNESS_PI": str(stub),
            "STUB_ARGS": str(args),
        }

    def _stub(self, work, args, write_marker=False):
        stub = work / "pi"
        marker = "open('from-pi.txt', 'w').write('pi\\n')\n" if write_marker else ""
        stub.write_text(
            "#!/usr/bin/env python3\n"
            "import os, sys\n"
            "handle = open(os.environ['STUB_ARGS'], 'a')\n"
            "handle.write('\\n'.join(sys.argv[1:]))\n"
            "handle.write('\\n---\\n')\n"
            "handle.close()\n"
            "prompt = sys.argv[-1] if len(sys.argv) > 1 else ''\n"
            "needle = os.environ.get('FAIL_STAGE') or ''\n"
            "if needle and needle in prompt:\n"
            "    raise SystemExit(1)\n"
            + marker
            + "print('TOKENS=1')\n"
            "print('COST=0')\n"
        )
        stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
        return stub

    def _log(self, repo):
        completed = subprocess.run(
            ["git", "-C", str(repo), "log", "--format=%B"],
            capture_output=True,
            text=True,
            check=True,
        )
        return completed.stdout


class GitHubAppTest(unittest.TestCase):
    def test_create_and_issues_use_the_installation_token(self):
        work = Path(tempfile.mkdtemp())
        key = work / "app.pem"
        subprocess.run(
            ["openssl", "genrsa", "-out", str(key), "2048"],
            check=True,
            capture_output=True,
        )
        token = "ghs_" + "installtoken1"
        calls = []

        def request(method, url, headers, body):
            calls.append((method, url, headers.get("Authorization", "")))
            if url.endswith("/access_tokens"):
                return 201, {"token": token}
            if url.endswith("/user/repos"):
                return 201, {
                    "clone_url": "https://github.com/acme/product-1.git",
                    "full_name": "acme/product-1",
                }
            if method == "GET":
                return 200, [
                    {"number": 4, "title": "product-1 analyse run-1", "state": "open"}
                ]
            return 201, {"number": 8}

        host = GitHubAppHost(
            {
                "GITHUB_APP_ID": "12345",
                "GITHUB_APP_PRIVATE_KEY": str(key),
                "GITHUB_APP_INSTALLATION_ID": "99",
            },
            request,
        )
        self.assertEqual(
            host.create("product-1"), "https://github.com/acme/product-1.git"
        )
        self.assertEqual(host.find_open("product-1 analyse run-1"), "4")
        self.assertEqual(host.open_issue("product-1 plan run-1", "plan the work"), "8")
        self.assertTrue(calls[0][2].startswith("Bearer "))
        self.assertNotIn(token, calls[0][2])
        self.assertEqual(calls[1][2].split(" ", 1)[1], token)
        self.assertEqual(full_name("https://github.com/acme/product-1.git"), "acme/product-1")
        seen = {}

        def run(argv, capture_output, text, check):
            del capture_output, text, check
            seen["argv"] = argv

            class Done(object):
                returncode = 0

            return Done()

        argv = host.push(work, "HEAD:refs/heads/main", run=run)
        self.assertNotIn("config", argv)
        self.assertEqual(argv[0], "git")
        joined = " ".join(argv)
        self.assertIn("credential.helper=", joined)
        self.assertNotIn("git config", joined)
        header = [item for item in argv if item.startswith("http.extraheader=")][0]
        decoded = base64.b64decode(header.split("Basic ", 1)[1]).decode("ascii")
        self.assertEqual(decoded, "x-access-token:" + token)

    def test_jwt_verifies_with_the_same_key(self):
        work = Path(tempfile.mkdtemp())
        key = work / "app.pem"
        public = work / "app.pub"
        subprocess.run(
            ["openssl", "genrsa", "-out", str(key), "2048"],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["openssl", "rsa", "-in", str(key), "-pubout", "-out", str(public)],
            check=True,
            capture_output=True,
        )
        signed = sign_app_jwt("12345", str(key), now=1700000000)
        header, payload, signature = signed.split(".")
        body = json.loads(_pad(payload))
        self.assertEqual(body["iss"], "12345")
        self.assertEqual(body["exp"] - body["iat"], 600)
        message = work / "msg"
        sig = work / "sig"
        message.write_bytes((header + "." + payload).encode("ascii"))
        sig.write_bytes(_pad(signature))
        verified = subprocess.run(
            [
                "openssl",
                "dgst",
                "-sha256",
                "-verify",
                str(public),
                "-signature",
                str(sig),
                str(message),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(verified.returncode, 0, verified.stderr)

    def test_select_host_uses_the_app_when_the_three_values_are_set(self):
        root = Path(tempfile.mkdtemp())
        environ = {
            "GITHUB_APP_ID": "1",
            "GITHUB_APP_PRIVATE_KEY": "unused",
            "GITHUB_APP_INSTALLATION_ID": "2",
        }
        self.assertIsInstance(select_host(environ, root, lambda *args: None), GitHubAppHost)
        self.assertIsInstance(select_host({}, root), LocalRepoHost)

    def test_usage_does_not_open_a_database(self):
        self.assertEqual(main([]), 1)


def _pad(segment):
    import base64

    text = segment + ("=" * (-len(segment) % 4))
    return base64.urlsafe_b64decode(text)



class PublicRepoTest(unittest.TestCase):
    def test_a_product_repo_is_public_unless_asked_private(self):
        from harness.stages.repos import GitHubAppHost

        seen = []

        def transport(method, url, body=None, headers=None):
            seen.append(body)
            return {"clone_url": "https://github.com/o/p.git", "full_name": "o/p"}

        base = {"GITHUB_APP_ID": "1", "GITHUB_APP_INSTALLATION_ID": "2", "GITHUB_APP_PRIVATE_KEY": "k"}
        for extra, private in (({}, False), ({"PRODUCT_REPO_PRIVATE": "1"}, True)):
            host = GitHubAppHost(dict(base, **extra), transport)
            host._call = lambda method, url, body: transport(method, url, body)
            host.create("p")
            self.assertIs(seen[-1]["private"], private)

    def test_a_committed_key_value_stops_the_push(self):
        from harness.stages.product import refuse_secret_values

        repo = Path(tempfile.mkdtemp())
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        (repo / "notes.txt").write_text("check the bearer token on every request\n")
        subprocess.run(["git", "-C", str(repo), "add", "notes.txt"], check=True)
        environ = {"OPENROUTER_API_KEY": "sk-or-v1-abcdefghijklmnop"}
        refuse_secret_values(repo, environ)
        (repo / "leak.txt").write_text("key=sk-or-v1-abcdefghijklmnop\n")
        subprocess.run(["git", "-C", str(repo), "add", "leak.txt"], check=True)
        with self.assertRaises(ValueError) as caught:
            refuse_secret_values(repo, environ)
        self.assertIn("leak.txt", str(caught.exception))
        self.assertNotIn("abcdefghijklmnop", str(caught.exception))



class CommitIdentityTest(unittest.TestCase):
    def test_a_product_commit_is_not_authored_by_the_person(self):
        from harness.stages.product import _identity
        from harness.stages.repos import LocalRepoHost

        repo = Path(tempfile.mkdtemp())
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.name", "A Person"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.email", "person@example.com"], check=True)
        _identity(repo, LocalRepoHost(Path(tempfile.mkdtemp())))
        (repo / "a.txt").write_text("a\n")
        subprocess.run(["git", "-C", str(repo), "add", "a.txt"], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "a"], check=True)
        shown = subprocess.run(
            ["git", "-C", str(repo), "log", "-1", "--format=%an <%ae>|%cn <%ce>"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()
        self.assertEqual(shown, "delivery-harness <harness@localhost>|delivery-harness <harness@localhost>")

    def test_the_app_commits_as_its_bot_account(self):
        from harness.stages.repos import GitHubAppHost

        calls = []

        def call(method, url, payload, signed=None):
            calls.append(url)
            if url.endswith("/app"):
                return {"slug": "my-harness"}
            return {"id": 42, "login": "my-harness[bot]"}

        host = GitHubAppHost({"GITHUB_APP_ID": "1", "GITHUB_APP_INSTALLATION_ID": "2", "GITHUB_APP_PRIVATE_KEY": "k"})
        host._call = call
        import harness.stages.repos as repos
        saved = repos.sign_app_jwt
        repos.sign_app_jwt = lambda app_id, key: "jwt"
        try:
            self.assertEqual(
                host.commit_identity(),
                ("my-harness[bot]", "42+my-harness[bot]@users.noreply.github.com"),
            )
            host.commit_identity()
        finally:
            repos.sign_app_jwt = saved
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[1].endswith("/users/my-harness%5Bbot%5D"))


if __name__ == "__main__":
    unittest.main()
