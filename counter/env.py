"""Refuse a process that can see factory credentials."""

import os

FORBIDDEN = ("FACTORY_TOKEN", "REGISTRATION_SECRET")


class EnvironmentError(SystemExit):
    """Startup stopped before the process listened."""


def assert_safe(environ=None):
    """Exit when a factory secret is present or the app token is missing."""
    env = os.environ if environ is None else environ
    for name in FORBIDDEN:
        if _present(env.get(name)):
            raise EnvironmentError(1)
    if not _present(env.get("APP_TOKEN")):
        raise EnvironmentError(1)
    bind = env.get("BIND", "127.0.0.1")
    if bind != "127.0.0.1":
        raise EnvironmentError(1)


def _present(value):
    return isinstance(value, str) and value.strip() != ""
