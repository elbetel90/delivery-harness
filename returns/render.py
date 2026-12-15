"""One plain sentence plus the support signature. Customer text is not copied in."""

SIGNATURE = "Halden Trail Support"


def render(decision):
    """Plain text. Rule ids are included. The signature is the last line."""
    sentence = _sentence(decision)
    if "\n" in sentence or "#" in sentence or "*" in sentence or "`" in sentence:
        raise ValueError("reply must be one plain sentence")
    return sentence + "\n" + SIGNATURE


def _sentence(decision):
    rules = ", ".join(decision.clauses)
    kind = decision.kind
    if kind == "ask_identifier":
        return "Please send the order number or the email on the order (%s)." % rules
    if kind == "hand_to_person":
        return "A person will take this (%s)." % rules
    if kind == "decline":
        return "This item is final sale, so a return is not available (%s)." % rules
    if kind == "no_return":
        return "This return is outside the window (%s)." % rules
    if kind == "refund":
        return "We will refund %s under %s." % (_text(decision.amount), rules)
    if kind == "credit":
        return "We will issue store credit of %s under %s." % (_text(decision.amount), rules)
    if kind == "credit_offer":
        return "We can offer store credit of %s or an exchange under %s." % (
            _text(decision.amount),
            rules,
        )
    if kind == "replacement":
        return "We will send a replacement and a free label under %s." % rules
    return "We will follow %s." % rules


def _text(amount):
    return format(amount, "f")
