"""Deploy a change without taking the current release down first.

A red gate does not move the pointer and does not report the change live.
A green gate starts the new process, checks it, then flips. The report
goes out only after that flip and a smoke delivery.
"""

from harness.change.holiday import policy_version
from harness.orders import transition
from harness.releases import live_version
from harness.runtime.flip import flip, restore_pointer
from harness.runtime.health import E5_FIXTURE, check
from harness.world.release import report_change_live
from harness.front_door.submit_order import world_order_id

_PROBE_KIND = "ticket.created"


def finish_change(
    connection,
    order_id,
    version,
    command,
    client,
    supervisor,
    proxy,
    app_token=None,
    extra_env=None,
    probe_kind=_PROBE_KIND,
    probe_payload=None,
):
    """Flip to the new release and report it, or leave the pointer where it is."""
    order = connection.execute(
        "SELECT product_id, state FROM orders WHERE order_id = ?",
        (order_id,),
    ).fetchone()
    if order is None:
        raise ValueError("order not found")
    product_id = order["product_id"]
    previous = live_version(product_id, connection)
    if order["state"] == "live":
        return {"state": "live", "reported": False}
    if order["state"] != "testing":
        return {"state": order["state"], "reported": False}
    gate = connection.execute(
        'SELECT "pass" FROM gate_results WHERE order_id = ? ORDER BY id DESC LIMIT 1',
        (order_id,),
    ).fetchone()
    if gate is None or not gate["pass"]:
        _move(connection, order_id, "failed", "checks have not passed")
        return {"state": "failed", "reported": False}
    release = connection.execute(
        "SELECT version, commit_sha FROM releases WHERE product_id = ? AND version = ?",
        (product_id, version),
    ).fetchone()
    if release is None:
        raise ValueError("release not found")
    if previous and not supervisor.running(product_id, previous):
        _move(connection, order_id, "failed", "previous release is not running")
        return {"state": "failed", "reported": False}
    env = dict(extra_env or {})
    env["POLICY_VERSION"] = policy_version(connection, product_id)
    started = supervisor.start(
        connection,
        product_id,
        version,
        command,
        app_token=app_token,
        extra_env=env,
    )
    if not check(connection, product_id, version, started["port"]):
        _move(connection, order_id, "failed", "health check failed")
        return {"state": "failed", "reported": False}
    running = []
    if previous and supervisor.running(product_id, previous):
        running.append(previous)
    if supervisor.running(product_id, version):
        running.append(version)
    if previous and previous not in running:
        _move(connection, order_id, "failed", "previous release is not running")
        return {"state": "failed", "reported": False}
    _move(connection, order_id, "deploying", None)
    flip(connection, product_id, version)
    smoke = proxy.deliver(
        {
            "product_id": product_id,
            "request_id": "smoke-" + version,
            "kind": probe_kind,
            "virtual_now": "2026-12-14T00:00:00Z",
            "payload": E5_FIXTURE if probe_payload is None else probe_payload,
        },
        connection,
        hold=False,
    )
    if smoke.get("status") == "handled" and smoke.get("summary") == "decline":
        report_change_live(client, world_order_id(connection, order_id), version, release["commit_sha"])
        _move(connection, order_id, "live", None)
        return {
            "state": "live",
            "reported": True,
            "running_before_flip": running,
        }
    restore_pointer(connection, product_id, previous)
    _move(connection, order_id, "failed", "smoke failed")
    return {"state": "failed", "reported": False}


def _move(connection, order_id, state, note):
    transition(order_id, state, None, note, connection)
    if connection.isolation_level is not None:
        connection.commit()
