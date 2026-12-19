"""Evidence export for one run.

python -m harness export <run_id> writes export/<run_id>/evidence.json.
The file has no factory token and no app token.
"""

import json
import os
import sys
from pathlib import Path

from harness.config import load_config
from harness.migrate import apply, connect
from harness.stages.costs import cost_by_release, cost_by_stage, cost_for_request

NOT_FOUND = "run not found"


def export_run(run_id, connection, directory):
    """Write the run's evidence JSON and return its path."""
    if not isinstance(run_id, str) or run_id.strip() == "":
        raise ValueError("missing run_id")
    document = _document(connection, run_id)
    root = Path(directory) / run_id
    root.mkdir(parents=True, exist_ok=True)
    path = root / "evidence.json"
    path.write_text(json.dumps(document, sort_keys=True, indent=2))
    return path


USAGE = "usage: python -m harness export <run_id> [--evidence <dir> [--checkouts <dir>]]"


def main(argv):
    """Command entry. argv is ['export', run_id], optionally with --evidence <dir>
    (and --checkouts <dir>) to write the code submission's per-run evidence folders."""
    if len(argv) > 2 and argv[0] == "export":
        return _evidence_main(argv)
    if len(argv) != 2 or argv[0] != "export":
        print(USAGE, file=sys.stderr)
        return 1
    database = load_config(os.environ).database_url
    if not database:
        print("database is not configured", file=sys.stderr)
        return 1
    connection = connect(database)
    apply(connection)
    try:
        path = export_run(argv[1], connection, Path("export"))
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 1
    finally:
        connection.close()
    print(path)
    return 0


def _evidence_main(argv):
    options = argv[2:]
    if len(options) not in (2, 4) or options[0] != "--evidence" or (len(options) == 4 and options[2] != "--checkouts"):
        print(USAGE, file=sys.stderr)
        return 1
    directory = options[1]
    work = os.environ.get("HARNESS_WORK_DIR") or str(Path.home() / ".cache" / "delivery-harness")
    checkouts = options[3] if len(options) == 4 else str(Path(work) / "products")
    database = load_config(os.environ).database_url
    if not database:
        print("database is not configured", file=sys.stderr)
        return 1
    from harness.evidence import write_evidence

    connection = connect(database)
    apply(connection)
    try:
        paths = write_evidence(argv[1], connection, directory, checkouts=checkouts)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 1
    finally:
        connection.close()
    for path in paths:
        print(path)
    return 0


def _document(connection, run_id):
    run = connection.execute(
        "SELECT factory_token, app_token, model_gateway_key FROM runs WHERE run_id = ?",
        (run_id,),
    ).fetchone()
    if run is None:
        raise ValueError(NOT_FOUND)
    secrets = [
        secret
        for secret in (run["factory_token"], run["app_token"], run["model_gateway_key"])
        if isinstance(secret, str) and len(secret) >= 8
    ]
    orders = [
        _order(row)
        for row in connection.execute(
            "SELECT order_id, run_id, kind, product_id, client_name, request_text, "
            "state, stage, note, release_snapshot, accepted_at "
            "FROM orders WHERE run_id = ? ORDER BY order_id",
            (run_id,),
        )
    ]
    product_ids = []
    order_ids = []
    for order in orders:
        order_ids.append(order["order_id"])
        if order["product_id"] and order["product_id"] not in product_ids:
            product_ids.append(order["product_id"])
    document = {
        "run_id": run_id,
        "orders": orders,
        "questions": _questions(connection, order_ids),
        "releases": _releases(connection, product_ids),
        "deliveries": _deliveries(connection, product_ids),
        "change_reports": _change_reports(connection, orders, product_ids),
        "ledger": _ledger(connection, product_ids),
        "mold_versions": _molds(connection, product_ids),
        "costs": _costs(connection, product_ids),
    }
    return _clean(document, secrets)


def _order(row):
    return {
        "order_id": row["order_id"],
        "run_id": row["run_id"],
        "kind": row["kind"],
        "product_id": row["product_id"],
        "client_name": row["client_name"],
        "request_text": row["request_text"],
        "state": row["state"],
        "stage": row["stage"],
        "note": row["note"],
        "release": row["release_snapshot"],
        "accepted_at": row["accepted_at"],
    }


def _questions(connection, order_ids):
    rows = _in_clause(
        connection,
        "SELECT order_id, persona, question, answer, asked_at, sequence "
        "FROM questions WHERE order_id IN (%s) ORDER BY sequence",
        order_ids,
    )
    return [
        {
            "order_id": row["order_id"],
            "persona_id": row["persona"],
            "question": row["question"],
            "answer": row["answer"],
            "asked_at": row["asked_at"],
            "sequence": row["sequence"],
        }
        for row in rows
    ]


def _releases(connection, product_ids):
    rows = _in_clause(
        connection,
        "SELECT product_id, version, repo_url, commit_sha, image_digest, notes, "
        "healthy, live FROM releases WHERE product_id IN (%s) ORDER BY version",
        product_ids,
    )
    return [
        {
            "product_id": row["product_id"],
            "version": row["version"],
            "repo_url": row["repo_url"],
            "commit_sha": row["commit_sha"],
            "image_digest": row["image_digest"],
            "notes": row["notes"],
            "healthy": row["healthy"],
            "live": row["live"],
        }
        for row in rows
    ]


def _deliveries(connection, product_ids):
    rows = _in_clause(
        connection,
        "SELECT request_id, status, summary, served_by_version, latency, error "
        "FROM deliveries WHERE product_id IN (%s) ORDER BY request_id",
        product_ids,
    )
    return [
        {
            "request_id": row["request_id"],
            "status": row["status"],
            "summary": row["summary"],
            "served_by_version": row["served_by_version"],
            "latency": row["latency"],
            "error": row["error"],
        }
        for row in rows
    ]


def _change_reports(connection, orders, product_ids):
    rows = _in_clause(
        connection,
        "SELECT product_id, version, commit_sha, live FROM releases "
        "WHERE product_id IN (%s) AND live = 1",
        product_ids,
    )
    live = {}
    for row in rows:
        live[row["product_id"]] = row
    reports = []
    for order in orders:
        if order.get("kind") != "change" or order.get("state") != "live":
            continue
        release = live.get(order.get("product_id"))
        if release is None:
            continue
        reports.append(
            {
                "order_id": order["order_id"],
                "version": release["version"],
                "commit_sha": release["commit_sha"],
            }
        )
    return reports


def _ledger(connection, product_ids):
    rows = _in_clause(
        connection,
        "SELECT product_id, stage, harness, model, tokens, cost, time, outcome, "
        "\"commit\" FROM stage_runs WHERE product_id IN (%s) ORDER BY id",
        product_ids,
    )
    return [
        {
            "product": row["product_id"],
            "stage": row["stage"],
            "harness": row["harness"],
            "model": row["model"],
            "tokens": row["tokens"],
            "cost": row["cost"],
            "time": row["time"],
            "outcome": row["outcome"],
            "commit": row["commit"],
        }
        for row in rows
    ]


def _molds(connection, product_ids):
    rows = _in_clause(
        connection,
        "SELECT product_id, version, rules, services, success_measures, decisions, answers "
        "FROM mold_versions WHERE product_id IN (%s) ORDER BY version",
        product_ids,
    )
    molds = []
    for row in rows:
        decisions = json.loads(row["decisions"]) if row["decisions"] else []
        answers = json.loads(row["answers"]) if row["answers"] else []
        molds.append(
            {
                "product": row["product_id"],
                "version": row["version"],
                "rules": row["rules"],
                "services": row["services"],
                "success_measures": row["success_measures"],
                "decisions": decisions,
                "answers": answers,
                "defaults": [
                    item["question_id"]
                    for item in decisions
                    if item.get("is_default") is True
                ],
            }
        )
    return molds


def _costs(connection, product_ids):
    by_stage = {}
    by_release = {}
    for product_id in product_ids:
        by_stage[product_id] = cost_by_stage(connection, product_id)
        releases = {}
        rows = connection.execute(
            "SELECT commit_sha FROM releases WHERE product_id = ?",
            (product_id,),
        ).fetchall()
        for row in rows:
            if row["commit_sha"]:
                releases[row["commit_sha"]] = cost_by_release(
                    connection, product_id, row["commit_sha"]
                )
        by_release[product_id] = releases
    by_request = {}
    for row in _in_clause(
        connection,
        "SELECT request_id FROM deliveries WHERE product_id IN (%s) ORDER BY request_id",
        product_ids,
    ):
        by_request[row["request_id"]] = cost_for_request(connection, row["request_id"])
    return {
        "by_stage": by_stage,
        "by_release": by_release,
        "by_request": by_request,
    }


def _in_clause(connection, sql, ids):
    if not ids:
        return []
    marks = ",".join("?" for _ in ids)
    return connection.execute(sql % marks, tuple(ids)).fetchall()


def _clean(value, secrets):
    if isinstance(value, str):
        for secret in secrets:
            value = value.replace(secret, "")
        if value.strip() == "":
            return None
        return value
    if isinstance(value, list):
        return [_clean(item, secrets) for item in value]
    if isinstance(value, dict):
        return {key: _clean(item, secrets) for key, item in value.items()}
    return value
