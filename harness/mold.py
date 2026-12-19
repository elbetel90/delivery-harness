"""Immutable mold versions.

A new version inserts a row. It does not rewrite an older version.
The product points at the current version. Builders can read the mold,
so a factory token, an app token, or holdout text is refused.
"""

import json
import os

from harness.config import load_config
from harness.migrate import apply, connect

HOLDOUT_DIR = "HARNESS_HOLDOUT_DIR"
NOT_FOUND = "product not found"
EXISTS = "mold version already exists"
TOKEN = "mold must not contain a token"
HOLDOUT = "mold must not contain holdout text"


def store(
    product,
    version,
    rules,
    services,
    success_measures,
    decisions,
    answers,
    connection=None,
):
    """Insert one mold version and point the product at it."""
    document = _document(
        product, version, rules, services, success_measures, decisions, answers
    )
    owned = connection is None
    if owned:
        connection = _open_configured()
    try:
        _write(connection, document)
    finally:
        if owned:
            connection.close()
    return document


def read(product, version, connection=None):
    """Return one stored version, including an older one."""
    _text(product, "product")
    _text(version, "version")
    owned = connection is None
    if owned:
        connection = _open_configured()
    try:
        return _read(connection, product, version)
    finally:
        if owned:
            connection.close()


def _document(product, version, rules, services, success_measures, decisions, answers):
    return {
        "product": _text(product, "product"),
        "version": _text(version, "version"),
        "rules": _text(rules, "rules"),
        "services": _text(services, "services"),
        "success_measures": _text(success_measures, "success_measures"),
        "decisions": _decisions(decisions),
        "answers": _answers(answers),
    }


def _write(connection, document):
    connection.isolation_level = None
    connection.execute("BEGIN IMMEDIATE")
    try:
        _refuse(connection, document)
        product = document["product"]
        version = document["version"]
        existing = connection.execute(
            "SELECT id FROM mold_versions WHERE product_id = ? AND version = ?",
            (product, version),
        ).fetchone()
        if existing is not None:
            raise ValueError(EXISTS)
        connection.execute(
            "INSERT INTO mold_versions ("
            "product_id, version, rules, services, success_measures, decisions, answers"
            ") VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                product,
                version,
                document["rules"],
                document["services"],
                document["success_measures"],
                json.dumps(document["decisions"]),
                json.dumps(document["answers"]),
            ),
        )
        cursor = connection.execute(
            "UPDATE products SET current_mold_version = ? WHERE product_id = ?",
            (version, product),
        )
        if cursor.rowcount != 1:
            raise ValueError(NOT_FOUND)
        connection.execute("COMMIT")
    except Exception:
        connection.execute("ROLLBACK")
        raise


def _read(connection, product, version):
    row = connection.execute(
        "SELECT version, rules, services, success_measures, decisions, answers "
        "FROM mold_versions WHERE product_id = ? AND version = ?",
        (product, version),
    ).fetchone()
    if row is None:
        raise ValueError("mold version not found")
    return {
        "product": product,
        "version": row["version"],
        "rules": row["rules"],
        "services": row["services"],
        "success_measures": row["success_measures"],
        "decisions": json.loads(row["decisions"]),
        "answers": json.loads(row["answers"]),
    }


def _decisions(decisions):
    if not isinstance(decisions, list) or not decisions:
        raise ValueError("missing decisions")
    stored = []
    for item in decisions:
        if not isinstance(item, dict):
            raise ValueError("decision must be an object")
        if not isinstance(item.get("is_default"), bool):
            raise ValueError("is_default must be true or false")
        stored.append(
            {
                "statement": _text(item.get("statement"), "statement"),
                "reason": _text(item.get("reason"), "reason"),
                "is_default": item["is_default"],
                "question_id": _text(item.get("question_id"), "question_id"),
            }
        )
    return stored


def _answers(answers):
    if not isinstance(answers, list):
        raise ValueError("missing answers")
    stored = []
    for item in answers:
        if not isinstance(item, dict):
            raise ValueError("answer must be an object")
        stored.append(
            {
                "persona": _text(item.get("persona"), "persona"),
                "question": _text(item.get("question"), "question"),
                "answer": _text(item.get("answer"), "answer"),
            }
        )
    return stored


def _refuse(connection, document):
    blob = json.dumps(document)
    for secret in _tokens(connection):
        if secret in blob:
            raise ValueError(TOKEN)
    for body in _holdout_texts():
        if body in blob:
            raise ValueError(HOLDOUT)


def _tokens(connection):
    found = []
    for row in connection.execute("SELECT factory_token, app_token FROM runs"):
        for secret in (row["factory_token"], row["app_token"]):
            if isinstance(secret, str) and len(secret) >= 8:
                found.append(secret)
    return found


def _holdout_texts():
    root = os.environ.get(HOLDOUT_DIR, "")
    if root.strip() == "":
        return []
    found = []
    for name in sorted(os.listdir(root)):
        path = os.path.join(root, name)
        if not os.path.isfile(path):
            continue
        try:
            handle = open(path, "r")
            try:
                text = handle.read()
            finally:
                handle.close()
        except (OSError, UnicodeError):
            continue
        if text.strip() != "":
            found.append(text.strip())
    return found


def _text(value, name):
    if not isinstance(value, str) or value.strip() == "":
        raise ValueError("missing " + name)
    return value


def _open_configured():
    database = load_config(os.environ).database_url
    if not database:
        raise ValueError("database is not configured")
    connection = connect(database)
    apply(connection)
    return connection
