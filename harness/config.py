"""Process configuration loaded from the environment.

The registration secret is read from the file named by
HARNESS_REGISTRATION_SECRET_PATH. The process never logs that value.
Personal access tokens are not configuration.
"""

import logging
import os
import re
import socket

logger = logging.getLogger("harness.config")

_ENV_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

LISTEN_ADDRESS = "HARNESS_LISTEN_ADDRESS"
PUBLIC_BASE_URL = "HARNESS_PUBLIC_BASE_URL"
DATABASE_URL = "HARNESS_DATABASE_URL"
REGISTRATION_SECRET_PATH = "HARNESS_REGISTRATION_SECRET_PATH"
NAME = "HARNESS_NAME"
VERSION = "HARNESS_VERSION"
REPO_URL = "HARNESS_REPO_URL"
HARNESSES = "HARNESS_HARNESSES"
MODELS = "HARNESS_MODELS"


class Config(object):
    def __init__(
        self,
        listen_address,
        public_base_url,
        database_url,
        registration_secret_path,
        name,
        version,
        repo_url,
        harnesses,
        models,
        registration_secret,
    ):
        self.listen_address = listen_address
        self.public_base_url = public_base_url
        self.database_url = database_url
        self.registration_secret_path = registration_secret_path
        self.name = name
        self.version = version
        self.repo_url = repo_url
        self.harnesses = harnesses
        self.models = models
        self.registration_secret = registration_secret

    def __repr__(self):
        return (
            "Config(name=%r, version=%r, listen_address=%r, registration_secret='***')"
            % (self.name, self.version, self.listen_address)
        )


def _split_list(value):
    if not value:
        return []
    return [item.strip() for item in value.split(",") if item.strip()]


def _parse_env_line(line):
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return None
    if stripped.startswith("export "):
        stripped = stripped[len("export "):].strip()
    if "=" not in stripped:
        return None
    key, value = stripped.split("=", 1)
    key = key.strip()
    if not _ENV_KEY.match(key):
        return None
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        value = value[1:-1]
    return key, value


def load_env_file(path=None, environ=None):
    """Fill unset names from a .env file. A name already in environ wins.

    A missing file is ignored. Values are not logged. Import does not call this.
    """
    if environ is None:
        environ = os.environ
    if path is None:
        path = os.path.join(os.getcwd(), ".env")
    try:
        with open(path, "r") as handle:
            text = handle.read()
    except (OSError, UnicodeError):
        return
    for line in text.splitlines():
        parsed = _parse_env_line(line)
        if parsed is None:
            continue
        key, value = parsed
        if key in environ:
            continue
        environ[key] = value


def load_config(environ):
    return Config(
        listen_address=environ.get(LISTEN_ADDRESS, ""),
        public_base_url=environ.get(PUBLIC_BASE_URL, ""),
        database_url=environ.get(DATABASE_URL, ""),
        registration_secret_path=environ.get(REGISTRATION_SECRET_PATH, ""),
        name=environ.get(NAME, ""),
        version=environ.get(VERSION, ""),
        repo_url=environ.get(REPO_URL, ""),
        harnesses=_split_list(environ.get(HARNESSES, "")),
        models=_split_list(environ.get(MODELS, "")),
        registration_secret="",
    )


def read_registration_secret(path):
    if not path:
        return ""
    try:
        with open(path, "r") as handle:
            return handle.read().strip()
    except (OSError, UnicodeError):
        return ""


def bind_port(address):
    host, separator, port = address.rpartition(":")
    if not separator or not host:
        raise ValueError("listen address must be host:port")
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind((host, int(port)))
    except Exception:
        sock.close()
        raise
    return sock


def start(environ=None, bind=None):
    """Load configuration and bind only after the registration secret is non-empty."""
    if environ is None:
        environ = os.environ
    if bind is None:
        bind = bind_port
    config = load_config(environ)
    config.registration_secret = read_registration_secret(config.registration_secret_path)
    if not config.registration_secret:
        logger.error("registration secret is missing or empty")
        raise SystemExit(1)
    logger.info(
        "harness starting name=%s version=%s listen=%s public_base_url=%s repo_url=%s",
        config.name,
        config.version,
        config.listen_address,
        config.public_base_url,
        config.repo_url,
    )
    bind(config.listen_address)
    return config
