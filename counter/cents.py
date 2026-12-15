"""Convert policy dollars to integer US cents."""

from decimal import Decimal

from returns.money import money


def to_cents(amount):
    """Integer cents. The policy value is decimal dollars, never a binary float."""
    scaled = money(amount) * Decimal("100")
    return int(scaled)


def from_cents(amount):
    """Dollar string from an integer cent count or a dollar string."""
    if isinstance(amount, str):
        return format(money(amount), "f")
    if isinstance(amount, bool) or not isinstance(amount, int):
        raise TypeError("cents must be an int or a dollar string")
    return format(money(Decimal(amount) / Decimal("100")), "f")
