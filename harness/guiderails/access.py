"""Name the env vars and remotes a release is about to run with.

Exit 1 when the app has the factory token, the builder has a holdout
remote, or either side has the registration secret. Values are not printed.
"""

import json
import sys

FACTORY_TOKEN = "FACTORY_TOKEN"
REGISTRATION_SECRET = "REGISTRATION_SECRET"
_HOLDOUT_ENV = ("HOLDOUT_READ_URL", "HOLDOUT_CREDENTIAL")


def problems(app_env, builder_env, remotes):
    """Variable names and remote lines that fail the review."""
    found = []
    app_names = _names(app_env)
    builder_names = _names(builder_env)
    if FACTORY_TOKEN in app_names:
        found.append(FACTORY_TOKEN)
    if REGISTRATION_SECRET in app_names:
        found.append(REGISTRATION_SECRET)
    if REGISTRATION_SECRET in builder_names:
        found.append(REGISTRATION_SECRET)
    for name in _HOLDOUT_ENV:
        if name in builder_names:
            found.append(name)
    for remote in _remotes(remotes):
        if "holdout" in remote.lower():
            found.append(remote)
    return found


def report(app_env, builder_env, remotes):
    """Three lists plus the names that failed. The text is the command output."""
    found = problems(app_env, builder_env, remotes)
    lines = ["app:"]
    lines.extend(_names(app_env))
    lines.append("builder:")
    lines.extend(_names(builder_env))
    lines.append("remotes:")
    lines.extend(_remotes(remotes))
    if found:
        lines.append("forbidden:")
        lines.extend(found)
    return "\n".join(lines) + "\n", found


def main(argv):
    """Read one fixture file and print the three lists."""
    if len(argv) != 1:
        print("usage: python -m harness audit-access <fixture>", file=sys.stderr)
        return 1
    try:
        with open(argv[0], "r") as handle:
            document = json.load(handle)
    except (OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 1
    if not isinstance(document, dict):
        print("fixture must be an object", file=sys.stderr)
        return 1
    text, found = report(
        document.get("app_env") or {},
        document.get("builder_env") or {},
        document.get("remotes") or [],
    )
    sys.stdout.write(text)
    if found:
        return 1
    return 0


def _names(env):
    if isinstance(env, dict):
        return sorted(str(key) for key in env.keys())
    if isinstance(env, list):
        return [str(item) for item in env]
    return []


def _remotes(remotes):
    if not isinstance(remotes, list):
        return []
    return [str(item) for item in remotes]
