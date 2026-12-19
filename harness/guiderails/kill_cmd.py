"""Local kill switch. It is not an MCP tool.

The flag stops the next stage and the next model call for this run.
It does not roll back world money, and it does not stop an in-flight delivery.
A Pi stage that is already inside turn_start pins tier_1 and stops
consulting the engine on the next decision.
"""

import os
import sys

from harness.change.kill import set_killed
from harness.config import load_config
from harness.migrate import apply, connect
from harness.stages.plugin import evaluate_session

NO_ROLLBACK = (
    "This does not roll back world money. An in-flight delivery is left to finish."
)


def apply_kill(connection, run_id):
    """Set the flag and return the lines the command prints."""
    set_killed(connection, run_id)
    return ["kill switch set for %s" % run_id, NO_ROLLBACK]


def route_off(plugin_dir, session):
    """Pin the next decision. The engine is not consulted."""
    session["off"] = True
    session["current"] = {"tier": "tier_1", "effort": "default"}
    return evaluate_session(plugin_dir, session)


def main(argv):
    """harness kill <run_id>."""
    if len(argv) != 1 or not str(argv[0]).strip():
        print("usage: python -m harness kill <run_id>", file=sys.stderr)
        return 1
    database = load_config(os.environ).database_url
    if not database:
        print("database is not configured", file=sys.stderr)
        return 1
    connection = connect(database)
    apply(connection)
    try:
        for line in apply_kill(connection, argv[0]):
            print(line)
    finally:
        connection.close()
    return 0
