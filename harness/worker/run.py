"""Worker process. It claims queued jobs and does not serve the front door.

A discover job moves that order to discovering. The loop returns to the
stop flag between claims. The MCP server does not start it.
"""

import sys

from harness.front_door.queue import claim
from harness.migrate import apply, connect
from harness.orders import transition


def run(database, worker_id, stop, claimed, poll=0.01):
    connection = connect(database)
    apply(connection)
    while not stop.is_set():
        job = claim(connection, worker_id)
        if job is not None:
            claimed.append(job)
            if job["job_type"] == "discover":
                transition(job["order_id"], "discovering", "discover", None, connection)
                connection.commit()
        stop.wait(poll)
    connection.close()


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
