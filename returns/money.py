"""Decimal money and a day count that uses only the dates it is given."""

import datetime
from decimal import Decimal, ROUND_HALF_UP

_CENTS = Decimal("0.01")
_HALF_UP = ROUND_HALF_UP


def money(value):
    """Scale 2, half away from zero. A binary float is refused."""
    if isinstance(value, float):
        raise TypeError("money must not be a binary float")
    if isinstance(value, bool) or value is None:
        raise TypeError("money must be decimal")
    amount = value if isinstance(value, Decimal) else Decimal(value)
    return amount.quantize(_CENTS, rounding=_HALF_UP)


def days_since(delivery_date, virtual_now):
    """Delivery day is day 0. Both arguments are dates, not the machine clock."""
    return (_as_date(virtual_now) - _as_date(delivery_date)).days


def as_date(value):
    """Parse a date. Datetime values keep their calendar day and drop the clock."""
    return _as_date(value)


def anniversary(delivery_date):
    """The same month and day next year. February 29 rolls to February 28."""
    delivery = _as_date(delivery_date)
    try:
        return delivery.replace(year=delivery.year + 1)
    except ValueError:
        return datetime.date(delivery.year + 1, 2, 28)


def within_anniversary(delivery_date, virtual_now):
    """True through the anniversary day in the virtual calendar."""
    return _as_date(virtual_now) <= anniversary(delivery_date)


def _as_date(value):
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    if not isinstance(value, str) or len(value) < 10:
        raise TypeError("a date is required")
    year, month, day = value[:10].split("-")
    return datetime.date(int(year), int(month), int(day))
