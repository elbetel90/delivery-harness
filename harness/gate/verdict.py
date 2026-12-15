"""The only file a builder may read from a gate run."""

import json
from pathlib import Path

RICH_NAMES = ("gate-detail.json", "assertions.txt", "pytest-output.txt")


def publish_verdict(product_repo, passed, failing_ids):
    """Write pass and failing ids, and remove richer logs from the worktree."""
    root = Path(product_repo)
    if not root.is_dir():
        raise ValueError("product repo is not a directory")
    _scrub(root)
    body = {"failing_ids": list(failing_ids), "pass": bool(passed)}
    text = json.dumps(body, sort_keys=True) + "\n"
    (root / "verdict.json").write_text(text)
    return body


def _scrub(root):
    for path in list(root.rglob("*")):
        if not path.is_file():
            continue
        if _richer(path):
            path.unlink()


def _richer(path):
    if any(part == ".git" for part in path.parts):
        return False
    if path.name in ("verdict.json", ".env"):
        return False
    if path.suffix == ".log":
        return True
    return path.name in RICH_NAMES
