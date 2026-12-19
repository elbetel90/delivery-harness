"""Evidence folders for the code submission, one set of files per run.

python -m harness export <run_id> --evidence <dir> writes, under <dir>:

    conversations/<run>.md and .json   every question asked, who answered, the answer, when
    deliveries/<run>.jsonl             every delivery and its answer
    ledger/<run>.jsonl                 every stage run: harness, model, tokens, cost, time, outcome, commit
    gate/<run>.json                    every gate decision: pass, failing check ids, when
    releases/<run>.json                every release, with its commit date when the checkout is here
    molds/<run>.json                   every mold version the run's products had

It reads the harness database and never writes to it. Tokens are removed the way
export_run removes them; the files hold no factory token, app token or gateway key.
evidence.json from export_run is left as it is.
"""

import json
import subprocess
from pathlib import Path

from harness.export import _clean, _document, _in_clause

FOLDERS = ("conversations", "deliveries", "ledger", "gate", "releases", "molds")


def write_evidence(run_id, connection, directory, checkouts=None):
    """Write the run's evidence files under directory and return their paths."""
    if not isinstance(run_id, str) or run_id.strip() == "":
        raise ValueError("missing run_id")
    document = _document(connection, run_id)
    secrets = _secrets(connection, run_id)
    orders = document["orders"]
    order_ids = [order["order_id"] for order in orders]
    product_ids = []
    for order in orders:
        if order["product_id"] and order["product_id"] not in product_ids:
            product_ids.append(order["product_id"])
    root = Path(directory)
    for folder in FOLDERS:
        (root / folder).mkdir(parents=True, exist_ok=True)
    name = _file_name(run_id)
    paths = []

    conversation = {"run_id": run_id, "orders": [_order_head(order) for order in orders],
                    "questions": document["questions"]}
    paths.append(_write(root / "conversations" / (name + ".json"), json.dumps(conversation, indent=2)))
    paths.append(_write(root / "conversations" / (name + ".md"), _conversation_text(run_id, orders,
                                                                                  document["questions"])))
    deliveries = _clean(_deliveries(connection, product_ids), secrets)
    paths.append(_write(root / "deliveries" / (name + ".jsonl"), _lines(deliveries)))
    ledger = _clean(_ledger(connection, product_ids), secrets)
    paths.append(_write(root / "ledger" / (name + ".jsonl"), _lines(ledger)))
    gate = _clean(_gate(connection, order_ids), secrets)
    paths.append(_write(root / "gate" / (name + ".json"), json.dumps({"run_id": run_id, "results": gate},
                                                                     indent=2)))
    releases = [dict(release, committed_at=_commit_date(checkouts, release))
                for release in document["releases"]]
    paths.append(_write(root / "releases" / (name + ".json"),
                        json.dumps({"run_id": run_id, "orders": [_order_head(order) for order in orders],
                                    "releases": releases, "change_reports": document["change_reports"]},
                                   indent=2)))
    paths.append(_write(root / "molds" / (name + ".json"),
                        json.dumps({"run_id": run_id, "molds": document["mold_versions"]}, indent=2)))
    return paths


def _secrets(connection, run_id):
    row = connection.execute(
        "SELECT factory_token, app_token, model_gateway_key FROM runs WHERE run_id = ?", (run_id,)
    ).fetchone()
    if row is None:
        return []
    return [value for value in (row["factory_token"], row["app_token"], row["model_gateway_key"])
            if isinstance(value, str) and len(value) >= 8]


def _order_head(order):
    return {key: order.get(key) for key in ("order_id", "kind", "product_id", "client_name", "state",
                                            "accepted_at")}


def _deliveries(connection, product_ids):
    rows = _in_clause(
        connection,
        "SELECT id, product_id, request_id, kind, virtual_now, status, summary, served_by_version, "
        "latency, error, retry_count FROM deliveries WHERE product_id IN (%s) ORDER BY id",
        product_ids,
    )
    return [{key: row[key] for key in row.keys() if key != "id"} for row in rows]


def _ledger(connection, product_ids):
    rows = _in_clause(
        connection,
        "SELECT product_id, stage, harness, model, tokens, cost, time, outcome, \"commit\" "
        "FROM stage_runs WHERE product_id IN (%s) ORDER BY id",
        product_ids,
    )
    return [{key: row[key] for key in row.keys()} for row in rows]


def _gate(connection, order_ids):
    rows = _in_clause(
        connection,
        "SELECT order_id, pass, failing_ids, elapsed_ms, recorded_at FROM gate_results "
        "WHERE order_id IN (%s) ORDER BY id",
        order_ids,
    )
    results = []
    for row in rows:
        try:
            failing = json.loads(row["failing_ids"]) if row["failing_ids"] else []
        except ValueError:
            failing = [row["failing_ids"]]
        results.append({"order_id": row["order_id"], "pass": bool(row["pass"]), "failing_ids": failing,
                        "elapsed_ms": row["elapsed_ms"], "recorded_at": row["recorded_at"]})
    return results


def _commit_date(checkouts, release):
    """The release commit's date from the product's checkout, when it is on this machine."""
    if not checkouts or not release.get("commit_sha") or not release.get("product_id"):
        return None
    repo = Path(checkouts) / str(release["product_id"])
    if not (repo / ".git").exists():
        return None
    completed = subprocess.run(
        ["git", "-C", str(repo), "show", "-s", "--format=%cI", str(release["commit_sha"])],
        capture_output=True, text=True, check=False,
    )
    value = completed.stdout.strip()
    return value or None


def _conversation_text(run_id, orders, questions):
    lines = ["# Discovery conversation, run %s" % run_id, ""]
    for order in orders:
        lines.append("- Order `%s` (%s) for %s, state %s" % (order["order_id"], order["kind"],
                                                             order.get("client_name") or "-",
                                                             order.get("state") or "-"))
    lines.append("")
    for item in questions:
        lines.append("## %s. %s, %s" % (item["sequence"], item["persona_id"], item["asked_at"] or ""))
        lines.append("")
        lines.append("**Q:** %s" % (item["question"] or ""))
        lines.append("")
        lines.append("**A:** %s" % (item["answer"] or ""))
        lines.append("")
    return "\n".join(lines)


def _lines(rows):
    return "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows)


def _file_name(run_id):
    return "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in run_id)


def _write(path, text):
    path.write_text(text)
    return path
