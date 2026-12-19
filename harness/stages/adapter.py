"""Run one stage in a product checkout. The child is not the harness process.

HARNESS_BUILD_CMD is a dry run. It records harness shell and does not claim
the Week 1 router ran. The production child is one fresh Pi process.
"""

import json
import os
import secrets
import shlex
import subprocess
from decimal import Decimal
from pathlib import Path
from urllib import request

from harness.ledger import append
from harness.stages.plugin import (
    applied_line,
    evidence_line,
    openrouter_key,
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
    prompt="",
):
    """Run the child and append one ledger row. Planning numbers are not the cost."""
    del tier, ticket_text, tool_paths
    source = os.environ if environ is None else environ
    result = run_child(
        product_id,
        stage,
        checkout,
        environ=source,
        timeout=timeout,
        plugin_dir=plugin_dir,
        prompt=prompt or "",
    )
    if result["outcome"] != "0":
        raise ValueError(result["error"] or "stage child failed")
    if result["decision"] is not None:
        record_evidence(
            connection, product_id, stage, result["decision"], result["tokens"]
        )
    stored = append(
        product_id,
        stage,
        result["harness"],
        result["model"],
        result["tokens"],
        result["cost"],
        result["time"],
        "0",
        source.get("STAGE_COMMIT", "none"),
        connection,
    )
    return {"decision": result["decision"], "ledger": stored}


def run_child(
    product_id,
    stage,
    checkout,
    environ=None,
    timeout=120,
    plugin_dir=None,
    prompt="",
):
    """Run one stage child. This does not write the ledger."""
    del product_id
    source = os.environ if environ is None else environ
    root = Path(__file__).resolve().parents[2]
    work = _checkout(checkout, root)
    mode = SHELL if source.get("HARNESS_BUILD_CMD") else PI
    if mode == PI:
        directory = plugin_dir or plugin_directory(source)
        if directory is None:
            raise ValueError("pinned plugin is not installed")
        model = "unrecorded"
        command = pi_command(directory, source.get("HARNESS_PI", "pi"))
        if prompt:
            command = command + ["--", prompt]
        env = stage_environment(source)
        if not env.get("OPENROUTER_API_KEY"):
            key = openrouter_key()
            if key:
                env["OPENROUTER_API_KEY"] = key
        trial = secrets.token_hex(8)
        env["ROUTED_HARNESS_POLICY"] = str(directory)
        env["ROUTE_TRIAL"] = trial
    else:
        directory = None
        trial = None
        model = source.get("HARNESS_LOCAL_MODEL", "local")
        command = shlex.split(source["HARNESS_BUILD_CMD"])
        env = child_environment(source)
    address = source.get("MODEL_GATEWAY_ADDRESS")
    if address:
        _post_gateway(address, source.get("MODEL_GATEWAY_KEY", ""), stage)
    tokens, cost, duration, returncode, error = _run(command, work, env, timeout)
    decision = None
    if mode == PI and trial is not None:
        applied = applied_line(directory, trial)
        if applied is not None:
            model = str(applied.get("tier") or "unrecorded")
            decision = {
                "tier": model,
                "rule": applied.get("rule") or "unrecorded",
                "effort": applied.get("effort") or "default",
                "fromSuggestion": False,
            }
            if applied.get("cost") is not None:
                cost = Decimal(str(applied["cost"]))
            incoming = int(applied.get("input_tokens") or 0)
            outgoing = int(applied.get("output_tokens") or 0)
            if incoming or outgoing:
                tokens = incoming + outgoing
    return {
        "outcome": "0" if returncode == 0 else "1",
        "harness": mode,
        "model": model,
        "tokens": tokens,
        "cost": cost,
        "time": duration,
        "decision": decision,
        "error": error,
    }


def record_evidence(connection, product_id, stage, decision, tokens):
    """Store the applied decision. The line does not include the customer text."""
    connection.execute(
        "INSERT INTO stage_evidence (product_id, stage, line) VALUES (?, ?, ?)",
        (product_id, stage, json_line(evidence_line(decision, tokens))),
    )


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


_ACTIVE = set()


def stop_children():
    """Stop every stage child still running, with everything it started. For worker shutdown."""
    import os
    import signal

    for child in list(_ACTIVE):
        # Signals and waits only: the stage's own thread may still be reading the pipes.
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(child.pid, sig)
            except (ProcessLookupError, PermissionError):
                break
            try:
                child.wait(timeout=5)
                break
            except subprocess.TimeoutExpired:
                continue
        _ACTIVE.discard(child)


def _run(command, checkout, env, timeout):
    import time

    started = time.time()
    # stdin is closed so a child never waits on the worker's input, and the
    # child leads its own process group so a timeout stops everything it started
    # (a grandchild holding the output pipes would otherwise keep us waiting).
    child = subprocess.Popen(
        command,
        cwd=str(checkout),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        universal_newlines=True,
        start_new_session=True,
    )
    _ACTIVE.add(child)
    try:
        stdout, stderr = child.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _stop_group(child)
        raise StageTimeout("stage child timed out")
    except BaseException:
        # Interrupted (the worker is stopping): the child and all it started go too.
        _stop_group(child)
        raise
    finally:
        _ACTIVE.discard(child)
    completed = subprocess.CompletedProcess(command, child.returncode, stdout, stderr)
    tokens, cost = _usage(completed.stdout)
    elapsed = int((time.time() - started) * 1000)
    error = completed.stderr.strip() or "stage child failed"
    secret = env.get("OPENROUTER_API_KEY") or ""
    if secret and secret in error:
        error = error.replace(secret, "")
    return tokens, cost, "%dms" % elapsed, completed.returncode, error.strip()


def _stop_group(child):
    import os
    import signal

    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(child.pid, sig)
        except (ProcessLookupError, PermissionError):
            return
        try:
            child.communicate(timeout=5)
            return
        except subprocess.TimeoutExpired:
            continue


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
