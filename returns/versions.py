"""One policy document per version. A call cannot mix two documents."""

# Numbers live in the document the caller names. decide does not keep a second copy.
VERSIONS = {
    "1": {
        "version": "1",
        "approval_limit": "250.00",
        "refund_days": 30,
        "credit_days": 60,
        "label_fee": "8.00",
        "late_credit_rate": "1",
        "holiday_refund_days": None,
    },
    "holiday": {
        "version": "holiday",
        "approval_limit": "150.00",
        "refund_days": 30,
        "credit_days": 60,
        "label_fee": "8.00",
        "late_credit_rate": "1.10",
        "holiday_refund_days": 45,
    },
}


def bind(version, presented=None):
    """Return the named document, or refuse a field taken from another version."""
    if version not in VERSIONS:
        raise ValueError("unknown policy version")
    official = dict(VERSIONS[version])
    if not presented:
        return official
    if presented.get("version") not in (None, version):
        raise ValueError("policy versions cannot be mixed")
    for key, value in presented.items():
        if key == "version":
            continue
        if key not in official or _same(official[key], value) is False:
            raise ValueError("policy versions cannot be mixed")
    return official


def _same(official, value):
    if official is None or value is None:
        return official is value
    return str(official) == str(value)
