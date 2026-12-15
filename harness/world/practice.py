"""practice_reset uses the factory token only.

Live-token calls happen only from the app process (TASK-100). This module
does not point the app token at a factory-only tool. The world client
refuses practice_reset when the token kind is app.
"""


def practice_reset(client):
    """Reset the practice copy. The attached token is the factory token."""
    return client.call("practice_reset", {}, "factory")
