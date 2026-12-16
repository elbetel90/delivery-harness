"""Worker process. It claims queued jobs and does not serve the front door.

A discover job moves that order to discovering. The loop returns to the
stop flag between claims. The MCP server does not start it.
"""

import sys

from harness.change.kill import is_killed
from harness.front_door.queue import claim
from harness.migrate import apply, connect
from harness.orders import transition

_STAGE_JOBS = ("build", "change")


def run(database, worker_id, stop, claimed, poll=0.01, stage_runner=None):
    connection = connect(database)
    apply(connection)
    while not stop.is_set():
        job = claim(connection, worker_id)
        if job is not None:
            claimed.append(job)
            if job["job_type"] == "discover":
                transition(job["order_id"], "discovering", "discover", None, connection)
                connection.commit()
            elif job["job_type"] in _STAGE_JOBS:
                _stage(connection, job, stage_runner)
        stop.wait(poll)
    connection.close()


def _stage(connection, job, stage_runner):
    """A killed run does not call the coding harness. Money is left as it is."""
    row = connection.execute(
        "SELECT run_id FROM orders WHERE order_id = ?",
        (job["order_id"],),
    ).fetchone()
    run_id = row["run_id"] if row is not None else None
    if is_killed(connection, run_id):
        return
    if stage_runner is not None:
        stage_runner(job)


def main(argv):
    if len(argv) != 3:
        print("usage: python -m harness.worker.run <database> <worker-id>", file=sys.stderr)
        return 1
    import threading

    stop = threading.Event()
    run(argv[1], argv[2], stop, [])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
