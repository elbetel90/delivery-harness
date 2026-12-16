"""Write the registration secret once. The command does not print it.

Losing the file means registering again. The path is outside product
repositories and outside the holdout store.
"""

import os
import sys

from harness.config import REGISTRATION_SECRET_PATH


def write_secret(path, secret):
    """Create or replace the secret file and force mode 0600."""
    if not isinstance(path, str) or path.strip() == "":
        raise ValueError("registration secret path is not configured")
    if not isinstance(secret, str) or secret == "":
        raise ValueError("secret is empty")
    directory = os.path.dirname(path)
    if directory and not os.path.isdir(directory):
        raise ValueError("registration secret directory is missing")
    handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(handle, secret.encode("utf-8"))
    finally:
        os.close(handle)
    os.chmod(path, 0o600)


def main(argv):
    """Read one secret from stdin and write the configured file."""
    if argv != ["set"]:
        print("usage: python -m harness secret set", file=sys.stderr)
        return 1
    path = os.environ.get(REGISTRATION_SECRET_PATH, "")
    if not path.strip():
        print("registration secret path is not configured", file=sys.stderr)
        return 1
    secret = sys.stdin.read()
    if secret.endswith("\n"):
        secret = secret[:-1]
    try:
        write_secret(path, secret)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 1
    print("Losing this file means registering again.")
    return 0
