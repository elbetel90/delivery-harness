"""Run one stage in a product checkout. The child is not the harness process.

HARNESS_BUILD_CMD is a dry run. It records harness shell and does not claim
the Week 1 router ran. The production child is one fresh Pi process.
"""

import json
import os
import shlex
import subprocess
from decimal import Decimal
from pathlib import Path
from urllib import request

from harness.ledger import append
from harness.stages.plugin import (
    evidence_line,
    first_decision,
    passed_environment,
    pi_command,
    plugin_directory,
    stage_environment,
)

SHELL = "shell"
PI = "pi"


class StageTimeout(RuntimeError):
    """The stage child exceeded its time limit."""


def child_environment(source):
    """Dry-run environment. Forbidden names are left behind, and the router is not claimed."""
    env = passed_environment(source)
    env.pop("ROUTE_APPLY", None)
    return env


def execute_stage(
    connection,
    product_id,
    stage,
    checkout,
    environ=None,
    timeout=120,
    tier="tier_3",
    ticket_text="",
    tool_paths=None,
    plugin_dir=None,
):
    """Run the child and append one ledger row. Planning numbers are not the cost."""
    source = os.environ if environ is None else environ
    root = Path(__file__).resolve().parents[2]
    work = _checkout(checkout, root)
    mode = SHELL if source.get("HARNESS_BUILD_CMD") else PI
    decision = None
    if mode == PI:
        directory = plugin_dir or plugin_directory(source)
        if directory is None:
            raise ValueError("pinned plugin is not installed")
        decision = first_decision(directory, tier, ticket_text, tool_paths)
        model = decision["tier"]
        command = pi_command(directory, source.get("HARNESS_PI", "pi"))
        env = stage_environment(source, model)
    else:
        model = source.get("HARNESS_LOCAL_MODEL", "local")
        command = shlex.split(source["HARNESS_BUILD_CMD"])
        env = child_environment(source)
    address = source.get("MODEL_GATEWAY_ADDRESS")
    if address:
        _post_gateway(address, source.get("MODEL_GATEWAY_KEY", ""), stage)
    tokens, cost, duration = _run(command, work, env, timeout)
    if decision is not None:
        connection.execute(
            "INSERT INTO stage_evidence (product_id, stage, line) VALUES (?, ?, ?)",
            (product_id, stage, json_line(evidence_line(decision, tokens))),
        )
    stored = append(
        product_id,
        stage,
        mode,
        model,
        tokens,
        cost,
        duration,
        "0",
        source.get("STAGE_COMMIT", "none"),
        connection,
    )
    return {"decision": decision, "ledger": stored}


def json_line(document):
    return json.dumps(document, sort_keys=True)


def _checkout(checkout, harness_root):
    path = Path(checkout).resolve()
    root = Path(harness_root).resolve()
    if path == root or root in path.parents:
        raise ValueError("stage directory must be a product checkout")
    if not path.is_dir():
        raise ValueError("checkout is missing")
    return path


def _run(command, checkout, env, timeout):
    import time

    started = time.time()
    try:
        completed = subprocess.run(
            command,
            cwd=str(checkout),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise StageTimeout("stage child timed out")
    if completed.returncode != 0:
        raise ValueError(completed.stderr.strip() or "stage child failed")
    tokens, cost = _usage(completed.stdout)
    elapsed = int((time.time() - started) * 1000)
    return tokens, cost, "%dms" % elapsed


def _usage(text):
    tokens = 0
    cost = Decimal("0")
    for line in text.splitlines():
        if line.startswith("TOKENS="):
            tokens = int(line.split("=", 1)[1].strip())
        elif line.startswith("COST="):
            cost = Decimal(line.split("=", 1)[1].strip())
    return tokens, cost


def _post_gateway(address, key, stage):
    import json

    body = json.dumps({"stage": stage}).encode("utf-8")
    req = request.Request(address, data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    if key:
        req.add_header("Authorization", "Bearer " + key)
    with request.urlopen(req, timeout=5) as response:
        response.read()
