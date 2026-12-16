"""GitHub App JWT and HTTP. The private key is not logged."""

import base64
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path
from urllib import error, request


def sign_app_jwt(app_id, private_key, now=None):
    """RS256 JWT for the installation-token exchange. exp stays under 10 minutes."""
    if now is None:
        now = int(time.time())
    header = _b64(
        json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode("utf-8")
    )
    payload = _b64(
        json.dumps(
            {"iat": now - 60, "exp": now + 540, "iss": str(app_id)},
            separators=(",", ":"),
        ).encode("utf-8")
    )
    signing = (header + "." + payload).encode("ascii")
    signature = _rsa_sign(signing, private_key)
    return header + "." + payload + "." + _b64(signature)


def github_request(method, url, headers, body):
    """One GitHub API call. Failures do not include the response body."""
    req = request.Request(url, data=body or None, headers=headers, method=method)
    try:
        with request.urlopen(req, timeout=30) as response:
            raw = response.read()
            status = response.status
    except error.HTTPError as exc:
        raw = exc.read()
        status = exc.code
    except error.URLError:
        raise ValueError("github app request failed")
    if not raw:
        return status, {}
    return status, json.loads(raw.decode("utf-8"))


def _b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _rsa_sign(message, private_key):
    raw = (
        private_key.encode("utf-8")
        if "BEGIN" in private_key
        else Path(private_key).read_bytes()
    )
    handle, name = tempfile.mkstemp()
    os.close(handle)
    path = Path(name)
    try:
        os.chmod(str(path), 0o600)
        path.write_bytes(raw)
        completed = subprocess.run(
            ["openssl", "dgst", "-sha256", "-sign", str(path)],
            input=message,
            capture_output=True,
            check=False,
        )
    finally:
        if path.exists():
            path.unlink()
    if completed.returncode != 0:
        raise ValueError("github app jwt failed")
    return completed.stdout
