"""Whether a front-door call may reach a tool handler.

The installed check refuses every call. Tests pass their own verifier.
A verifier is called with a Check and returns true only when the handler may run.
"""


class Check(object):
    def __init__(self, headers, body):
        self.headers = headers
        self.body = body


def deny(_check):
    """Refuse the call. No tool handler runs."""
    return False
