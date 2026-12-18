"""Finish a deploy only after a local decline can be served.

Order: a passing gate, a loopback process, health, the pointer, one smoke
delivery, then mark_build_complete. A failed health or smoke does not call
mark_build_complete. image_digest is recorded on the release and sent when
it is present. No container runtime is assumed.
"""

from harness.orders import transition
from harness.releases import live_version
from harness.runtime.flip import flip, restore_pointer
from harness.runtime.health import E5_FIXTURE, check
from harness.runtime.supervisor import NOT_CONFIGURED
from harness.world.release import mark_build_complete
from harness.front_door.submit_order import world_order_id

_PROBE_KIND = "ticket.created"


def finish_deploy(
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
    """Run the release and mark the build complete only if smoke declines."""
    order = connection.execute(
        "SELECT product_id, state FROM orders WHERE order_id = ?",
        (order_id,),
    ).fetchone()
    if order is None:
        raise ValueError("order not found")
    if order["state"] != "testing":
        raise ValueError("illegal transition")
    product_id = order["product_id"]
    gate = connection.execute(
        'SELECT "pass" FROM gate_results WHERE order_id = ? ORDER BY id DESC LIMIT 1',
        (order_id,),
    ).fetchone()
    if gate is None or not gate["pass"]:
        raise ValueError("checks have not passed")
    release = connection.execute(
        "SELECT version, repo_url, commit_sha, notes, image_digest "
        "FROM releases WHERE product_id = ? AND version = ?",
        (product_id, version),
    ).fetchone()
    if release is None:
        raise ValueError("release not found")
    if command is None and _present(release["image_digest"]):
        raise ValueError(NOT_CONFIGURED)
    previous = live_version(product_id, connection)
    started = supervisor.start(
        connection,
        product_id,
        version,
        command,
        app_token=app_token,
        image_digest=release["image_digest"],
        extra_env=extra_env,
    )
    if not check(connection, product_id, version, started["port"]):
        _move(connection, order_id, "failed", "health check failed")
        return {"state": "failed"}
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
        mark_build_complete(
            client,
            world_order_id(connection, order_id),
            {
                "product_id": product_id,
                "version": version,
                "repo_url": release["repo_url"],
                "commit_sha": release["commit_sha"],
                "notes": release["notes"],
                "image_digest": release["image_digest"],
            },
        )
        _move(connection, order_id, "live", None)
        return {"state": "live"}
    restore_pointer(connection, product_id, previous)
    _move(connection, order_id, "failed", "smoke failed")
    return {"state": "failed"}


def _move(connection, order_id, state, note):
    transition(order_id, state, None, note, connection)
    if connection.isolation_level is not None:
        connection.commit()


def _present(value):
    return isinstance(value, str) and value.strip() != ""
