"""The app's ledger.

Money rows are unique on ticket, line, and action. A ticket keeps the policy
version stored the first time it is seen. With a path, rows live in one
SQLite file that every version of the app shares, so an approval asked for
by one version is paid by the next, once.
"""

import json
import sqlite3
import threading

from returns.money import money

_TABLES = (
    "CREATE TABLE IF NOT EXISTS effects (key TEXT PRIMARY KEY, row TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS approvals (key TEXT PRIMARY KEY, approval_id TEXT, row TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS pending (key TEXT PRIMARY KEY, amount TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS tickets (ticket_id TEXT PRIMARY KEY, row TEXT NOT NULL)",
)


class Store(object):
    def __init__(self, path=None):
        self.path = path
        self.effects = {}
        self.approvals = {}
        self.by_approval = {}
        self.pending = {}
        self.tickets = {}
        self._lock = threading.Lock()
        if path:
            with self._connect() as connection:
                for statement in _TABLES:
                    connection.execute(statement)

    def effect(self, key):
        if self.path:
            return self._get("SELECT row FROM effects WHERE key = ?", key)
        return self.effects.get(key)

    def add_effect(self, key, amount_cents, action, detail):
        row = {
            "idempotency_key": key,
            "amount_cents": amount_cents,
            "action": action,
            "detail": detail,
        }
        if self.path:
            return self._insert_or_get("effects", "key", key, row)
        if key in self.effects:
            return self.effects[key]
        self.effects[key] = row
        return row

    def approval_by_key(self, key):
        if self.path:
            return self._get("SELECT row FROM approvals WHERE key = ?", key)
        return self.approvals.get(key)

    def approval_by_id(self, approval_id):
        if not approval_id:
            return None
        if self.path:
            return self._get("SELECT row FROM approvals WHERE approval_id = ?", approval_id)
        return self.by_approval.get(approval_id)

    def approval_by_ticket(self, ticket_id):
        """The approval asked for this ticket, when a decision does not carry its id."""
        if not ticket_id:
            return None
        prefix = "%s:" % ticket_id
        if self.path:
            return self._get(
                "SELECT row FROM approvals WHERE key LIKE ? AND key LIKE '%:approval' ORDER BY rowid DESC",
                prefix.replace("%", "") + "%",
            )
        for key in sorted(self.approvals, reverse=True):
            if key.startswith(prefix) and key.endswith(":approval"):
                return self.approvals[key]
        return None

    def add_approval(self, key, approval_id, ticket_id, line_id, amount, summary, policy_version, context=None):
        row = {
            "idempotency_key": key,
            "approval_id": approval_id,
            "ticket_id": ticket_id,
            "line_id": line_id,
            "amount": format(money(amount), "f"),
            "summary": summary,
            "policy_version": policy_version,
            "context": dict(context or {}),
            "event_id": None,
            "done": False,
        }
        if self.path:
            with self._lock, self._connect() as connection:
                connection.execute(
                    "INSERT OR IGNORE INTO approvals (key, approval_id, row) VALUES (?, ?, ?)",
                    (key, approval_id, json.dumps(row)),
                )
            return self.approval_by_key(key)
        if key in self.approvals:
            return self.approvals[key]
        self.approvals[key] = row
        if approval_id:
            self.by_approval[approval_id] = row
        return row

    def save_approval(self, row):
        """Persist a changed approval row (event id, done). In memory it is the same dict."""
        if not self.path:
            return row
        with self._lock, self._connect() as connection:
            connection.execute(
                "UPDATE approvals SET row = ? WHERE key = ?",
                (json.dumps(row), row["idempotency_key"]),
            )
        return row

    def set_pending(self, ticket_id, line_id, amount):
        key = "%s:%s" % (ticket_id, line_id)
        value = format(money(amount), "f")
        if self.path:
            with self._lock, self._connect() as connection:
                connection.execute(
                    "INSERT OR REPLACE INTO pending (key, amount) VALUES (?, ?)", (key, value)
                )
            return value
        self.pending[key] = value
        return value

    def pending_amount(self, ticket_id, line_id):
        key = "%s:%s" % (ticket_id, line_id)
        if self.path:
            with self._connect() as connection:
                found = connection.execute(
                    "SELECT amount FROM pending WHERE key = ?", (key,)
                ).fetchone()
            return found[0] if found else None
        return self.pending.get(key)

    def remember_ticket(self, ticket_id, policy_version):
        row = {"policy_version": policy_version}
        if self.path:
            return self._insert_or_get("tickets", "ticket_id", ticket_id, row)
        found = self.tickets.get(ticket_id)
        if found is None:
            found = row
            self.tickets[ticket_id] = found
        return found

    def _connect(self):
        connection = sqlite3.connect(self.path, timeout=10)
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    def _get(self, sql, value):
        with self._connect() as connection:
            found = connection.execute(sql, (value,)).fetchone()
        return json.loads(found[0]) if found else None

    def _insert_or_get(self, table, column, key, row):
        with self._lock, self._connect() as connection:
            connection.execute(
                "INSERT OR IGNORE INTO %s (%s, row) VALUES (?, ?)" % (table, column),
                (key, json.dumps(row)),
            )
            found = connection.execute(
                "SELECT row FROM %s WHERE %s = ?" % (table, column), (key,)
            ).fetchone()
        return json.loads(found[0])
