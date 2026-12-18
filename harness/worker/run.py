"""Worker process. It claims queued jobs and does not serve the front door.

With no job runner, a discover job only moves that order to discovering.
main() runs every job type through harness.worker.jobs. The loop returns
to the stop flag between claims. The MCP server does not start it.
"""

import os
import sys

from harness.change.kill import is_killed
from harness.config import load_config, load_env_file
from harness.log import configure_logging, emit
from harness.front_door.queue import claim
from harness.migrate import apply, connect
from harness.orders import transition

_STAGE_JOBS = ("build", "change")


def run(database, worker_id, stop, claimed, poll=0.01, stage_runner=None, jobs=None):
    connection = connect(database)
    apply(connection)
    while not stop.is_set():
        job = claim(connection, worker_id)
        if job is not None:
            claimed.append(job)
            if jobs is not None:
                _run_job(connection, job, jobs)
            elif job["job_type"] == "discover":
                transition(job["order_id"], "discovering", "discover", None, connection)
                connection.commit()
            elif job["job_type"] in _STAGE_JOBS:
                _stage(connection, job, stage_runner)
        stop.wait(poll)
    connection.close()


def _run_job(connection, job, jobs):
    """A killed run starts no job. Money already moved stays moved."""
    row = connection.execute(
        "SELECT run_id FROM orders WHERE order_id = ?",
        (job["order_id"],),
    ).fetchone()
    if row is not None and is_killed(connection, row["run_id"]):
        return None
    emit("info", event="job", order_id=job["order_id"], job_type=job["job_type"])
    result = jobs.handle(job)
    emit(
        "info",
        event="job_done",
        order_id=job["order_id"],
        job_type=job["job_type"],
        outcome=(result or {}).get("state"),
    )
    return result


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
    """python -m harness.worker.run [<database> <worker-id>]. Reads .env for unset names."""
    load_env_file()
    configure_logging()
    if len(argv) == 3:
        database, worker_id = argv[1], argv[2]
    elif len(argv) == 1:
        database, worker_id = load_config(os.environ).database_url, "worker-1"
    else:
        print("usage: python -m harness.worker.run [<database> <worker-id>]", file=sys.stderr)
        return 1
    if not database:
        print("database is not configured", file=sys.stderr)
        return 1
    import threading

    from harness.worker.jobs import Jobs

    import signal

    from harness.stages.adapter import stop_children

    def _terminate(signum, frame):
        # SIGTERM ends the worker like Ctrl-C, so the cleanup below runs.
        raise KeyboardInterrupt()

    signal.signal(signal.SIGTERM, _terminate)
    stop = threading.Event()
    jobs = Jobs(database)
    emit("info", event="worker_starting", worker_id=worker_id, poll_seconds=0.5)
    try:
        run(database, worker_id, stop, [], poll=0.5, jobs=jobs)
    except KeyboardInterrupt:
        pass
    finally:
        stop_children()
        jobs.supervisor.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
