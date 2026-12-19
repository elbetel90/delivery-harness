"""The contract gate: the harness's own copy of the example tests, run against a build.

Every client's build must pass it. The builder may not edit tests, but the gate does
not rely on that: it copies the build, puts the harness's clean tests in place of the
build's, and runs them in a separate process with no factory secrets in its environment.
The tests check the Factory contract every client shares (health, the smoke delivery,
every delivery kind, the app token, the world's result layers), never one client's rules.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
# Black-box only: the app is started and spoken to the way Sim Hours speaks to it. Tests of
# one layout's internal modules are not a gate: another layout is a valid design.
CONTRACT_TEST = REPO / "harness" / "specs" / "generic" / "counter" / "tests" / "test_process.py"
TIMEOUT = 240
_SECRETS = ("FACTORY_TOKEN", "REGISTRATION_SECRET", "SIMHOURS", "HOLDOUT", "GITHUB", "OPENROUTER",
            "API_KEY", "PRIVATE_KEY", "APP_TOKEN")

# Runs inside the copy; prints one JSON line with every test id and the failing ones.
_RUNNER = """
import json, sys, unittest
suite = unittest.defaultTestLoader.discover("counter/tests", top_level_dir=".")
ids = []
def walk(item):
    if isinstance(item, unittest.TestSuite):
        for inner in item:
            walk(inner)
    else:
        ids.append(item.id())
walk(suite)
result = unittest.TextTestRunner(stream=sys.stderr, verbosity=1).run(suite)
failing = [case.id() for case, _ in result.failures + result.errors]
print(json.dumps({"check_ids": ids, "failing": failing}))
"""


def contract_checks(checkout, environ=None, test=CONTRACT_TEST):
    """Return (passed, failing_ids, check_ids) for the build in checkout."""
    folder = Path(tempfile.mkdtemp(prefix="contract-gate-"))
    try:
        app = folder / "app"
        # A database left in the build would replay old answers: the gate starts it fresh.
        shutil.copytree(str(checkout), str(app),
                        ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc", "*.sqlite*", "*.db",
                                                      "*.db-*", "*.sqlite3*"))
        target = app / "counter" / "tests"
        if target.exists():
            shutil.rmtree(str(target))
        if not (app / "counter").is_dir():
            return False, ["contract:no_counter_package"], ["contract:no_counter_package"]
        target.mkdir()
        (target / "__init__.py").write_text("")
        shutil.copyfile(str(test), str(target / "test_contract.py"))
        try:
            completed = subprocess.run(
                [sys.executable, "-c", _RUNNER],
                cwd=str(app),
                env=_clean_env(environ),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                universal_newlines=True,
                timeout=TIMEOUT,
            )
        except subprocess.TimeoutExpired:
            return False, ["contract:timeout"], ["contract:timeout"]
        return _parse(completed.stdout)
    finally:
        shutil.rmtree(str(folder), ignore_errors=True)


def _parse(stdout):
    for line in reversed((stdout or "").splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                found = json.loads(line)
            except ValueError:
                continue
            ids = ["contract:" + _short(item) for item in found.get("check_ids") or []]
            failing = ["contract:" + _short(item) for item in found.get("failing") or []]
            if not ids:
                return False, ["contract:no_tests_ran"], ["contract:no_tests_ran"]
            return not failing, failing, ids
    return False, ["contract:no_result"], ["contract:no_result"]


def _short(test_id):
    """counter.tests.test_process.ProcessTest.test_x -> test_process.test_x"""
    parts = str(test_id).split(".")
    return "%s.%s" % (parts[-3], parts[-1]) if len(parts) >= 3 else str(test_id)


def _clean_env(environ):
    source = os.environ if environ is None else environ
    env = {key: value for key, value in source.items()
           if not any(word in key.upper() for word in _SECRETS)}
    env["PATH"] = source.get("PATH") or os.environ.get("PATH", "")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.pop("PYTHONPATH", None)
    return env


def holdout_covers(directory, client_name):
    """True when the held-back store says it has checks for this client.

    The store lists its clients in covers.json ({"clients": [...]}). The harness names
    no client: a store without that file covers nobody, and only the contract gate runs.
    """
    if not directory or not client_name:
        return False
    path = Path(str(directory)) / "covers.json"
    try:
        listed = json.loads(path.read_text()).get("clients") or []
    except (OSError, ValueError, AttributeError):
        return False
    wanted = str(client_name).strip().lower()
    return any(str(item).strip().lower() == wanted for item in listed)
