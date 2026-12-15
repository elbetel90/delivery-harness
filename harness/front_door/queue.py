"""Durable job queue. Enqueue returns before any worker runs.

A job row stores the order id and the job type. It does not store tokens.
"""

import time

JOB_TYPES = ("discover", "build", "deploy", "change")


def _now():
    seconds = time.time()
    whole = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(seconds))
    fraction = int((seconds % 1) * 1000000)
    return "%s.%06dZ" % (whole, fraction)


def enqueue(connection, order_id, job_type, available_at=None, commit=True):
    """Insert one job. The caller does not wait for a worker."""
    if job_type not in JOB_TYPES:
        raise ValueError("job type must be discover, build, deploy, or change")
    if available_at is None:
        available_at = _now()
    cursor = connection.execute(
        "INSERT INTO jobs (order_id, job_type, available_at) VALUES (?, ?, ?)",
        (order_id, job_type, available_at),
    )
    if commit:
        connection.commit()
    return cursor.lastrowid


def claim(connection, worker_id, now=None):
    """Lock one available job for this worker. Another worker gets none."""
    if now is None:
        now = _now()
    cursor = connection.execute(
        "UPDATE jobs SET locked_at = ?, locked_by = ? "
        "WHERE id = ("
        "SELECT id FROM jobs WHERE locked_at IS NULL AND available_at <= ? "
        "ORDER BY id LIMIT 1"
        ") AND locked_at IS NULL",
        (now, worker_id, now),
    )
    connection.commit()
    if cursor.rowcount != 1:
        return None
    row = connection.execute(
        "SELECT id, order_id, job_type FROM jobs WHERE locked_by = ? AND locked_at = ?",
        (worker_id, now),
    ).fetchone()
    if row is None:
        return None
    return {"id": row["id"], "order_id": row["order_id"], "job_type": row["job_type"]}
