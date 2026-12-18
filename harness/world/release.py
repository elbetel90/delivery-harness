"""Explicit release calls. Nothing here runs because a deploy finished.

TASK-077 and TASK-124 decide when to call. These functions only build the body
and send it with the factory token.

Both calls are idempotent per run (a repeat returns the first result), so a call that
was lost to the network (a timeout, a dropped connection, a 5xx) is sent again rather
than failing an order whose app is already live.
"""

import time

from harness.world.mcp import WorldToolError

WAITS = (5, 10, 20, 40, 60, 60)


def mark_build_complete(client, order_id, release):
    """Send mark_build_complete. A missing image digest is omitted."""
    body = {
        "product_id": _required(release, "product_id"),
        "version": _required(release, "version"),
        "repo_url": _required(release, "repo_url"),
        "commit_sha": _required(release, "commit_sha"),
    }
    notes = release.get("notes")
    if isinstance(notes, str) and notes.strip() != "":
        body["notes"] = notes
    digest = release.get("image_digest")
    if isinstance(digest, str) and digest.strip() != "":
        body["image_digest"] = digest
    payload = {"order_id": order_id, "release": body}
    return _send(client, "mark_build_complete", payload)


def report_change_live(client, order_id, version, commit_sha):
    """Send a change report whose body is order_id, version, and commit_sha only."""
    payload = {
        "order_id": order_id,
        "version": version,
        "commit_sha": commit_sha,
    }
    return _send(client, "report_change_live", payload)


def _send(client, tool, payload, waits=WAITS, sleep=time.sleep):
    """Call once; on a network failure wait and call again, up to len(waits) more times."""
    for attempt in range(len(waits) + 1):
        try:
            return client.call(tool, payload, "factory")
        except Exception as exc:
            if attempt >= len(waits) or not _network(exc):
                raise
            sleep(waits[attempt])


def _network(exc):
    """A lost call, not a refusal: the world never answered, or answered with a 5xx."""
    if isinstance(exc, WorldToolError):
        return exc.code == "unreachable" or (exc.status is not None and exc.status >= 500)
    return isinstance(exc, (OSError, TimeoutError))


def _required(release, name):
    value = release.get(name)
    if not isinstance(value, str) or value.strip() == "":
        raise ValueError("missing " + name)
    return value
