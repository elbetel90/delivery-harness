"""Run the holdout command after evaluate and record the verdict.

A passing suite still waits until a person has approved the checks, or
CHECKS_APPROVED=1 is set in the harness environment. The product repo is
not a source for that flag.
"""

import json
import os
import subprocess
import time

from harness.front_door.queue import enqueue
from harness.gate.approval import AWAITING, approved, remember_reads
from harness.gate.results import record
from harness.gate.store import holdout_directory, require_distinct_credential
from harness.gate.verdict import publish_verdict
from harness.orders import _strip_note, transition


def run_gate(connection, order_id, product_repo, holdout_command, version, environ=None):
    """Record the holdout verdict. Deploy is enqueued only after approval."""
    source = os.environ if environ is None else environ
    require_distinct_credential(source)
    if not holdout_command:
        raise ValueError("holdout command is missing")
    order = _order(connection, order_id)
    if order["state"] != "testing":
        raise ValueError("gate runs after evaluate")
    directory = holdout_directory(source.get("HOLDOUT_READ_URL"))
    started = time.perf_counter()
    try:
        completed = subprocess.run(
            list(holdout_command),
            cwd=str(directory),
            env=_command_env(source),
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except subprocess.TimeoutExpired:
        elapsed = _elapsed(started)
        record(connection, order_id, False, ["timeout"], elapsed)
        publish_verdict(product_repo, False, ["timeout"])
        transition(order_id, "failed", "gate", "holdout failed: timeout", connection)
        connection.commit()
        return {"state": "failed", "enqueued": False}
    elapsed = _elapsed(started)
    passed, failing, check_ids = _parse(completed.stdout, completed.returncode)
    record(connection, order_id, passed, failing, elapsed)
    publish_verdict(product_repo, passed, failing)
    if not passed:
        transition(order_id, "failed", "gate", _fail_note(failing), connection)
        connection.commit()
        return {"state": "failed", "enqueued": False}
    if not approved(connection, order["product_id"], version, source):
        _awaiting(connection, order_id)
        connection.commit()
        return {"state": "testing", "enqueued": False}
    remember_reads(connection, order["product_id"], version, check_ids)
    enqueue(connection, order_id, "deploy", commit=False)
    connection.commit()
    return {"state": "testing", "enqueued": True}


def _order(connection, order_id):
    row = connection.execute(
        "SELECT state, product_id, run_id FROM orders WHERE order_id = ?",
        (order_id,),
    ).fetchone()
    if row is None:
        raise ValueError("order not found")
    return row


def _awaiting(connection, order_id):
    row = connection.execute(
        "SELECT run_id FROM orders WHERE order_id = ?",
        (order_id,),
    ).fetchone()
    note = _strip_note(connection, row["run_id"], AWAITING)
    connection.execute(
        "UPDATE orders SET note = ? WHERE order_id = ?",
        (note, order_id),
    )


def _fail_note(failing):
    if not failing:
        return "holdout failed"
    return "holdout failed: " + ", ".join(failing)


def _parse(stdout, returncode):
    parsed = None
    for line in reversed(stdout.splitlines()):
        candidate = line.strip()
        if not candidate.startswith("{") or not candidate.endswith("}"):
            continue
        try:
            parsed = json.loads(candidate)
        except ValueError:
            continue
        break
    if isinstance(parsed, dict) and "pass" in parsed:
        failing = [_text(item) for item in (parsed.get("failing_ids") or [])]
        check_ids = [_text(item) for item in (parsed.get("check_ids") or [])]
        ok = bool(parsed["pass"]) and returncode == 0
        return ok, failing, check_ids
    if returncode == 0:
        return True, [], []
    return False, [], []


def _text(item):
    if not isinstance(item, str) or item.strip() == "":
        raise ValueError("check id must be a string")
    return item


def _command_env(source):
    env = {}
    for key, value in source.items():
        env[key] = value
    if "PATH" not in env:
        env["PATH"] = os.environ.get("PATH", "")
    return env


def _elapsed(started):
    return max(0, int(round((time.perf_counter() - started) * 1000)))
