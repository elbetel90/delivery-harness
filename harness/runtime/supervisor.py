"""Start a release on loopback and remember its pid and port.

Two versions may run at once. Shutdown stops the processes this supervisor
started. A printed bind other than 127.0.0.1 is refused.
"""

import os
import select
import socket
import subprocess
import threading
import time

BIND = "127.0.0.1"
NOT_CONFIGURED = "container runtime is not configured"
_READ_SECONDS = 5
_ACCEPT_SECONDS = 2


class Supervisor:
    def __init__(self):
        self._lock = threading.Lock()
        self._children = {}
        self._tokens = {}

    def start(
        self,
        connection,
        product_id,
        version,
        command,
        app_token=None,
        image_digest=None,
        extra_env=None,
    ):
        """Launch command, wait until its loopback port accepts, store pid and port."""
        if command is None:
            if isinstance(image_digest, str) and image_digest.strip() != "":
                raise ValueError(NOT_CONFIGURED)
            raise ValueError("missing command")
        if isinstance(command, str) or not command:
            raise ValueError("missing command")
        key = (product_id, version)
        with self._lock:
            current = self._children.get(key)
            if current is not None and current.poll() is None:
                raise ValueError("release is already running")
        env = _child_env(app_token, extra_env)
        log = _app_log(extra_env, version)
        try:
            child = subprocess.Popen(
                list(command),
                stdout=subprocess.PIPE,
                stderr=log,
                env=env,
                cwd=_release_folder(env),
            )
        finally:
            if hasattr(log, "close"):
                log.close()
        try:
            bind, port = _read_bind(child)
            _close_pipes(child)
            if bind != BIND:
                raise ValueError("bind must be 127.0.0.1")
            _wait_accept(port)
        except Exception:
            _kill(child)
            raise
        connection.execute(
            "UPDATE releases SET pid = ?, port = ? WHERE product_id = ? AND version = ?",
            (child.pid, port, product_id, version),
        )
        if connection.isolation_level is not None:
            connection.commit()
        with self._lock:
            self._children[key] = child
            self._tokens[key] = app_token
        return {"pid": child.pid, "port": port, "bind": bind}

    def token_of(self, product_id, version):
        with self._lock:
            return self._tokens.get((product_id, version))

    def running(self, product_id, version):
        with self._lock:
            child = self._children.get((product_id, version))
        return child is not None and child.poll() is None

    def stop(self, product_id, version):
        """Stop one process. The pointer is left alone."""
        with self._lock:
            child = self._children.pop((product_id, version), None)
            self._tokens.pop((product_id, version), None)
        if child is not None:
            _kill(child)

    def shutdown(self):
        with self._lock:
            keys = list(self._children)
        for product_id, version in keys:
            self.stop(product_id, version)


_SECRET_MARKS = ("TOKEN", "SECRET", "PRIVATE_KEY", "CREDENTIAL", "API_KEY", "RELAY_KEY", "PASSWORD")


def _release_folder(env):
    """Where the app starts. python -m puts the working folder first on sys.path,
    so a release started from the harness checkout would import the harness's
    own packages instead of the release. The release folder (its PYTHONPATH)
    is the working folder; without one, an empty folder is, never the checkout."""
    folder = env.get("PYTHONPATH", "").split(os.pathsep)[0]
    if folder and os.path.isdir(folder):
        return folder
    return _EMPTY


_EMPTY = os.path.join(os.path.sep, "tmp") if os.path.isdir(os.path.join(os.path.sep, "tmp")) else os.path.sep


def _child_env(app_token, extra_env):
    """The worker's environment minus every secret. Only the app token goes in."""
    env = {}
    for key, value in os.environ.items():
        if any(mark in key.upper() for mark in _SECRET_MARKS):
            continue
        if key.startswith("GITHUB_APP_") or key.startswith("HOLDOUT_"):
            continue
        env[key] = value
    env["PYTHONUNBUFFERED"] = "1"
    env.pop("FACTORY_TOKEN", None)
    if extra_env:
        for key, value in extra_env.items():
            if key == "FACTORY_TOKEN":
                continue
            env[str(key)] = str(value)
    if isinstance(app_token, str) and app_token.strip() != "":
        env["APP_TOKEN"] = app_token
    else:
        env.pop("APP_TOKEN", None)
    return env


def _read_bind(child):
    bind = None
    port = None
    pending = b""
    deadline = time.time() + _READ_SECONDS
    while time.time() < deadline and (bind is None or port is None):
        if child.poll() is not None:
            break
        remaining = deadline - time.time()
        if remaining <= 0:
            break
        ready, _, _ = select.select([child.stdout], [], [], remaining)
        if not ready:
            continue
        chunk = os.read(child.stdout.fileno(), 4096)
        if not chunk:
            break
        pending += chunk
        while b"\n" in pending and (bind is None or port is None):
            line, pending = pending.split(b"\n", 1)
            text = line.decode("utf-8", "replace").strip()
            if text.startswith("BIND="):
                bind = text.split("=", 1)[1].strip()
            elif text.startswith("PORT="):
                port = int(text.split("=", 1)[1].strip())
    if bind is None or port is None:
        raise ValueError("release did not print its port")
    return bind, port


def _wait_accept(port):
    deadline = time.time() + _ACCEPT_SECONDS
    while time.time() < deadline:
        try:
            sock = socket.create_connection((BIND, port), 0.2)
        except OSError:
            time.sleep(0.05)
            continue
        sock.close()
        return
    raise ValueError("port did not accept a connection")


def _kill(child):
    if child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=2)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=2)
    _close_pipes(child)


def _close_pipes(child):
    for pipe in (child.stdout, child.stderr):
        if pipe is not None and not pipe.closed:
            pipe.close()


def _app_log(extra_env, version):
    """The app's stderr (world call shapes, tracebacks) goes to app-<version>.log in its
    state folder, so a live problem can be read afterwards. No state folder: discarded."""
    folder = (extra_env or {}).get("APP_STATE_DIR")
    if not folder:
        return subprocess.DEVNULL
    try:
        os.makedirs(folder, exist_ok=True)
        return open(os.path.join(folder, "app-%s.log" % version), "ab")
    except OSError:
        return subprocess.DEVNULL
