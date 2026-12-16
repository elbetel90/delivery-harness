"""Refuse a call whose host is not the world or the model gateway.

The check runs before a transport is asked to open a socket.
"""

from urllib.parse import urlsplit


def assert_allowed(url, world_url, gateway_url=None):
    """Raise WorldError when url is not an allowed https host."""
    from harness.world.client import WorldError

    if not isinstance(url, str) or not isinstance(world_url, str):
        raise WorldError("host is not the configured world")
    target = urlsplit(url)
    if target.scheme != "https" or not target.netloc:
        raise WorldError("host is not the configured world")
    allowed = [urlsplit(world_url).netloc]
    if isinstance(gateway_url, str) and gateway_url.strip() != "":
        gateway = urlsplit(gateway_url)
        if gateway.scheme == "https" and gateway.netloc:
            allowed.append(gateway.netloc)
    if target.netloc not in allowed:
        raise WorldError("host is not the configured world")
