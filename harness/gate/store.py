"""Holdout checkout for the gate process.

The builder job spec is the stage environment. That environment does not
carry the holdout remote or its credential.
"""

from pathlib import Path

from harness.stages.plugin import passed_environment


def holdout_directory(url):
    """Return the holdout checkout after reading it."""
    if not isinstance(url, str) or url.strip() == "":
        raise ValueError("holdout read url is missing")
    if url.startswith("file://"):
        raw = url[len("file://"):]
    else:
        raw = url
    path = Path(raw)
    if not path.is_dir():
        raise ValueError("holdout repo is not readable")
    for child in path.iterdir():
        if child.is_file():
            child.read_text()
            break
    return path


def read_holdout_file(url, name):
    """Read one file from the holdout checkout."""
    return (holdout_directory(url) / name).read_text()


def require_distinct_credential(environ):
    """The holdout key is not the product GitHub App key."""
    holdout = environ.get("HOLDOUT_CREDENTIAL")
    app_key = environ.get("GITHUB_APP_PRIVATE_KEY")
    if holdout and app_key and holdout == app_key:
        raise ValueError("holdout credential must differ from the GitHub App key")


def builder_job_spec(environ):
    """Environment a builder process may see. No holdout remote."""
    spec = passed_environment(environ)
    for key in spec:
        if "HOLDOUT" in key.upper():
            raise ValueError("builder job spec has a holdout remote")
    return spec
