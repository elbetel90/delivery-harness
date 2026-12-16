"""JSON log lines. Correlation ids stay top-level. Customer text and tokens do not."""

import json
import logging

logger = logging.getLogger("harness.event")

CORRELATION_FIELDS = (
    "run_id",
    "order_id",
    "product_id",
    "request_id",
    "version",
    "event",
)
REDACTED_FIELDS = (
    "message",
    "customer_message",
    "customer_text",
    "body",
    "payload",
    "text",
    "token",
    "factory_token",
    "app_token",
    "registration_secret",
    "authorization",
    "bearer",
    "secret",
    "model_gateway_key",
    "relay_key",
)
_LEVELS = {
    "debug": logging.DEBUG,
    "info": logging.INFO,
    "warning": logging.WARNING,
    "error": logging.ERROR,
}


def configure_logging(stream=None):
    """Send harness log lines to stderr, one per line, flushed as written.

    Without this nothing is configured and info lines are dropped. Does
    nothing when the process already has a handler.
    """
    import sys

    root = logging.getLogger()
    if root.handlers:
        return
    handler = logging.StreamHandler(stream if stream is not None else sys.stderr)
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%H:%M:%S"))
    root.addHandler(handler)
    root.setLevel(logging.INFO)


def redact(value):
    """Replace a customer message or token with its length."""
    if value is None:
        length = 0
    elif isinstance(value, str):
        length = len(value)
    else:
        length = len(json.dumps(value, sort_keys=True))
    return {"length": length}


def latency_ms(start, end):
    """Elapsed time in whole milliseconds."""
    return int(round((end - start) * 1000.0))


def emit(level, **fields):
    """Write one JSON log line. Redacted fields are lengths, not bodies."""
    record = {"level": level}
    for key, value in fields.items():
        if key in REDACTED_FIELDS:
            record[key] = redact(value)
        else:
            record[key] = value
    if "event" not in record:
        record["event"] = level
    line = json.dumps(record, sort_keys=True, separators=(",", ":"))
    logger.log(_LEVELS.get(level, logging.INFO), "%s", line)
    return line
