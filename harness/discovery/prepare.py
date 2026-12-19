"""Write the catalog mold for an order that has no person answers.

This does not call a world. Unanswered catalog items stay marked as defaults.
"""

from harness.discovery.catalog import CATALOG
from harness.discovery.mold_writer import SUCCESS_PHRASE, write_mold
from harness.discovery.rules_text import RULES

SERVICES = "help desk, order lookup, money movement, team chat, and a label"


def install_catalog_mold(connection, product_id, version="1"):
    """Insert one mold version from the catalog. The product row must exist."""
    return write_mold(
        product_id,
        version,
        RULES,
        SERVICES,
        SUCCESS_PHRASE,
        [],
        list(CATALOG),
        connection,
    )
