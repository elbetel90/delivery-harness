"""Identity returned by the describe tool.

The payload is the factory's public name and the harnesses and models it
declares. It does not read the database and it does not include tokens.
"""

import os

from harness.config import load_config


def describe_identity(config):
    return {
        "contract_version": "1",
        "name": config.name,
        "version": config.version,
        "repo_url": config.repo_url,
        "harnesses": list(config.harnesses),
        "models": list(config.models),
    }


def describe(_arguments, environ=None):
    if environ is None:
        environ = os.environ
    return describe_identity(load_config(environ))
