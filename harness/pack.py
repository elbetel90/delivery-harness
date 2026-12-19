"""Evidence pack, delivery log, issue watch, and the credit check.

The pack is the JSON export plus the mold, the release SHAs, the access
review, and a one-page note. It does not contain a token. The issue watch
stays off unless WATCH_OPEN_ISSUES is 1.
"""

import json
import os

from harness.export import export_run
from harness.log import emit

CREDIT_HEADING = "## Third-party"


def log_delivery(fields):
    """One delivery line. Outcome, error class, retries, latency, model calls.

    The customer body is not a field on this line.
    """
    return emit(
        "info",
        event="deliver",
        request_id=fields.get("request_id"),
        outcome=fields.get("outcome"),
        error_class=fields.get("error_class"),
        retry_count=fields.get("retry_count") or 0,
        latency=fields.get("latency"),
        model_calls=fields.get("model_calls") or 0,
    )


def log_stored_delivery(connection, product_id, request_id):
    """Read one stored delivery and log it. The payload column is not read."""
    row = connection.execute(
        "SELECT request_id, status, error, retry_count, latency, model_cost "
        "FROM deliveries WHERE product_id = ? AND request_id = ?",
        (product_id, request_id),
    ).fetchone()
    if row is None:
        raise ValueError("delivery not found")
    model_calls = 0
    if row["model_cost"] not in (None, ""):
        model_calls = 1
    return log_delivery(
        {
            "request_id": row["request_id"],
            "outcome": row["status"],
            "error_class": row["error"],
            "retry_count": row["retry_count"] or 0,
            "latency": row["latency"],
            "model_calls": model_calls,
        }
    )


def watch_delivery(host, delivery, environ=None):
    """Open one issue for a failed delivery when the flag is on.

    The same request id does not open a second issue. The body has ids and
    the error class. It does not copy customer text.
    """
    source = os.environ if environ is None else environ
    if source.get("WATCH_OPEN_ISSUES") != "1":
        return None
    status = delivery.get("status")
    money_error = delivery.get("money_error")
    if status != "rejected" and not money_error:
        return None
    request_id = delivery.get("request_id")
    if not isinstance(request_id, str) or request_id.strip() == "":
        return None
    title = "delivery %s" % request_id
    existing = host.find_open(title)
    if existing is not None:
        return existing
    error_class = delivery.get("error_class") or money_error or ""
    body = "request_id: %s\nerror_class: %s\n" % (request_id, error_class)
    return host.open_issue(title, body)


def build_pack(connection, run_id, directory, audit_text):
    """Write export/<run_id>/ and return that directory."""
    evidence_path = export_run(run_id, connection, directory)
    root = evidence_path.parent
    document = json.loads(evidence_path.read_text())
    (root / "mold.json").write_text(
        json.dumps(document["mold_versions"], sort_keys=True, indent=2)
    )
    shas = []
    for release in document["releases"]:
        shas.append("%s %s" % (release["version"], release["commit_sha"]))
    (root / "releases.txt").write_text("\n".join(shas) + ("\n" if shas else ""))
    (root / "access-audit.txt").write_text(audit_text if isinstance(audit_text, str) else "")
    (root / "OPERATOR.md").write_text(_note(document))
    return root


def direct_dependencies(pyproject_text):
    """Names inside the dependencies array. An empty array returns none."""
    start = pyproject_text.find("dependencies")
    if start < 0:
        return []
    bracket = pyproject_text.find("[", start)
    end = pyproject_text.find("]", bracket)
    if bracket < 0 or end < 0:
        return []
    names = []
    for raw in pyproject_text[bracket + 1:end].split(","):
        item = raw.strip().strip('"').strip("'")
        if item == "":
            continue
        name = item.split("[", 1)[0].split(">", 1)[0].split("=", 1)[0].split("<", 1)[0]
        name = name.strip()
        if name:
            names.append(name)
    return names


def credit_gap(pyproject_text, readme_text):
    """Dependency names missing from the Third-party section.

    An empty dependency list has no gap. The line "no new credit" covers a
    dependency the operator has already accepted as internal.
    """
    names = direct_dependencies(pyproject_text)
    if not names:
        return []
    section = _credit_section(readme_text)
    if "no new credit" in section.lower():
        return []
    missing = []
    for name in names:
        if name not in section:
            missing.append(name)
    return missing


def _note(document):
    defaults = []
    for mold in document["mold_versions"]:
        for question_id in mold.get("defaults") or []:
            if question_id not in defaults:
                defaults.append(question_id)
    live = None
    for release in document["releases"]:
        if release.get("live"):
            live = release["commit_sha"]
    pair = []
    for delivery in document["deliveries"]:
        if delivery.get("status") in ("deferred", "handled"):
            pair.append("%s (%s)" % (delivery["request_id"], delivery["status"]))
    lines = [
        "# Operator note",
        "",
        "Defaulted question ids: %s" % (", ".join(defaults) if defaults else "none"),
        "Questions are in evidence.json.",
        "E2 pair: %s" % (", ".join(pair) if pair else "none"),
        "Live commit: %s" % (live or "none"),
        "",
        "Do not edit this pack after the run without noting the edit.",
        "The contract check and the scored run are started by the operator.",
        "This pack does not contain a relay key.",
        "",
    ]
    return "\n".join(lines)


def _credit_section(readme_text):
    start = readme_text.find(CREDIT_HEADING)
    if start < 0:
        return ""
    rest = readme_text[start + len(CREDIT_HEADING):]
    nxt = rest.find("\n## ")
    if nxt < 0:
        return rest
    return rest[:nxt]
