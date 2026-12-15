"""Explicit release calls. Nothing here runs because a deploy finished.

TASK-077 and TASK-124 decide when to call. These functions only build the body
and send it with the factory token.
"""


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
    return client.call("mark_build_complete", payload, "factory")


def report_change_live(client, order_id, version, commit_sha):
    """Send a change report whose body is order_id, version, and commit_sha only."""
    payload = {
        "order_id": order_id,
        "version": version,
        "commit_sha": commit_sha,
    }
    return client.call("report_change_live", payload, "factory")


def _required(release, name):
    value = release.get(name)
    if not isinstance(value, str) or value.strip() == "":
        raise ValueError("missing " + name)
    return value
