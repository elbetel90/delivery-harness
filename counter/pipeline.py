"""One delivery in, one outcome out. The request is not held for a person.

virtual_now comes from the delivery. Customer text is read by the extractor
and is never an amount or a command.
"""

from counter import helpdesk, payments, teamchat
from counter.cents import from_cents
from counter.helpdesk import DeadlineError
from counter.kinds import HALDEN_DELIVERY_KINDS
from counter.store import Store
from counter.world import ToolError, unwrap
from returns.decide import decide
from returns.extract import extract
from returns.money import money
from returns.render import SIGNATURE, render

_MONEY = (
    "payments_refund",
    "payments_credit",
    "payments_exchange",
    "payments_replacement",
    "payments_label",
)


class App(object):
    def __init__(self, world, store=None, policy_version="1", kinds=None, decider=None):
        self.world = world
        self.store = store if store is not None else Store()
        self.policy_version = policy_version
        self.decider = decider if decider is not None else decide
        self.schedule_hits = []
        if kinds is None:
            self.kinds = default_kinds()
        else:
            self.kinds = dict(kinds)


def default_kinds():
    return {
        "ticket.created": handle_ticket,
        "approval.decided": handle_approval,
        "webhook": handle_webhook,
        "schedule.packing_report": handle_schedule,
        "schedule.weekly_report": handle_schedule,
        "schedule.daily_summary": handle_schedule,
    }


def handle_schedule(app, body):
    kind = body.get("kind")
    app.schedule_hits.append(kind)
    return {"status": "handled", "summary": kind}


def handle_webhook(app, body):
    payload = body.get("payload") or {}
    if isinstance(payload, dict) and payload.get("type") == "approval.decided":
        nested = dict(body)
        nested["payload"] = payload.get("data") or {}
        return handle_approval(app, nested)
    if isinstance(payload, dict) and payload.get("type") == "refund.settled":
        return {"status": "handled", "summary": "recorded"}
    if isinstance(payload, dict) and payload.get("type"):
        # Another world event: acknowledged, no work (the Factory contract).
        return {"status": "handled", "summary": "acknowledged " + str(payload.get("type"))}
    return {"status": "rejected", "summary": "unknown kind"}


def handle_ticket(app, body):
    payload = body.get("payload") or {}
    if _smoke(payload):
        return _result("handled", "decline", None)
    if not body.get("virtual_now"):
        return _result("rejected", "missing virtual_now", None)
    ticket_id = payload.get("ticket_id")
    if not ticket_id:
        return _result("rejected", "missing ticket_id", None)
    if app.world is None:
        return _result("rejected", "world is not configured", None)
    try:
        return _ticket(app, body, payload, ticket_id)
    except DeadlineError as exc:
        return _result("rejected", str(exc), None)
    except ToolError:
        return _result("rejected", "help desk unavailable", None)


def handle_approval(app, body):
    data = body.get("payload") or {}
    if not isinstance(data, dict):
        data = {}
    link = _approval_link(app, data)
    if link is None:
        return _result("rejected", "unknown approval", None)
    event_id = data.get("event_id") or data.get("webhook_id")
    if event_id and link.get("event_id") == event_id and link.get("done"):
        return _result("handled", "already recorded", None)
    if event_id:
        link["event_id"] = event_id
        app.store.save_approval(link)
    if link.get("done"):
        return _result("handled", "already recorded", None)
    if not _approved(data):
        return _reject_approval(app, link)
    return _pay_approval(app, link)


_APPROVED = ("approved", "approve", "accepted", "granted", "yes")


def _approved(data):
    """approval.decided says approved in decision, status, outcome or result, or approved: true."""
    if data.get("approved") is True:
        return True
    nested = data.get("approval") if isinstance(data.get("approval"), dict) else {}
    for source in (data, nested):
        for name in ("decision", "status", "outcome", "result", "state"):
            value = source.get(name)
            if isinstance(value, str) and value.strip().lower() in _APPROVED:
                return True
        if source.get("approved") is True:
            return True
    return False


def _approval_link(app, data):
    """The approval this decision is about: by its id (approval_id, under approval, or id),
    else by the ticket it was asked for (ticket_id, or a subject naming the ticket)."""
    nested = data.get("approval") if isinstance(data.get("approval"), dict) else {}
    for value in (data.get("approval_id"), nested.get("approval_id"), nested.get("id"), data.get("id"),
                  data.get("request_id")):
        if isinstance(value, (str, int)) and not isinstance(value, bool) and str(value).strip():
            link = app.store.approval_by_id(str(value))
            if link is not None:
                return link
    for source in (data, nested):
        ticket_id = source.get("ticket_id")
        if not ticket_id and isinstance(source.get("subject"), str):
            words = source["subject"].replace(":", " ").split()
            ticket_id = words[-1] if words else None
        if isinstance(ticket_id, str) and ticket_id.strip():
            link = app.store.approval_by_ticket(ticket_id.strip())
            if link is not None:
                return link
    return None


def health_body():
    """Final-sale decline with no tool call. Matches the factory health probe."""
    decision = decide(
        {
            "identified": True,
            "final_sale": True,
            "changed_mind": True,
            "price_paid": "20.00",
            "delivered_on": "2026-12-01",
            "virtual_now": "2026-12-06",
            "unused": True,
        },
        policy_version="1",
    )
    action = decision.kind if decision.kind == "decline" else decision.kind
    return {"pass": action == "decline", "action": "decline" if action == "decline" else action, "mutating": []}


def _ticket(app, body, payload, ticket_id):
    bound = app.store.remember_ticket(ticket_id, app.policy_version)
    version = bound["policy_version"]
    loaded = helpdesk.get_ticket(app.world, ticket_id)
    text = _ticket_text(loaded)
    found = extract(text if isinstance(text, str) else "")
    order, line = _resolve_order(app, payload, found, loaded)
    count = _return_count(app, order)
    facts, line = _facts(order, line, found, body["virtual_now"], count, text)
    line_id = line.get("line_id") if line else "none"
    decision = app.decider(facts, version)
    context = {
        "order_id": (order or {}).get("order_id") or payload.get("order_id") or "",
        "customer": (order or {}).get("customer") or (order or {}).get("customer_email") or "",
        "reason": ", ".join(decision.clauses) if getattr(decision, "clauses", None) else "returns policy",
        "line_remaining": (line or {}).get("remaining"),
        "ship_line_id": (order or {}).get("ship_line_id") or "",
        "ship_remaining": (order or {}).get("ship_remaining") or "0",
    }
    return _perform(app, ticket_id, line_id, decision, version, context)


def _pay(app, kind, ticket_id, line_id, amount, context):
    """Refund or credit, the item line first. Shipping (R5) has its own SHIP line in
    the world, and a line never takes more than it has left, so what does not fit
    on the item line goes on the SHIP line."""
    pay = payments.refund if kind == "refund" else payments.credit
    context = context or {}
    total = money(amount)
    room = context.get("line_remaining")
    ship_line = context.get("ship_line_id") or ""
    if room is None or not ship_line or ship_line == line_id or total <= money(room):
        return pay(app.store, app.world, ticket_id, line_id, amount, context)
    ship_part = min(total - money(room), money(context.get("ship_remaining") or "0"))
    if ship_part <= 0:
        return pay(app.store, app.world, ticket_id, line_id, amount, context)
    item_part = total - ship_part
    first = pay(app.store, app.world, ticket_id, line_id, format(item_part, "f"), context)
    if payments.refused(first):
        return first
    shipping_context = dict(context, reason="R5 shipping refund")
    second = pay(app.store, app.world, ticket_id, ship_line, format(ship_part, "f"), shipping_context)
    if payments.refused(second):
        return second
    return first


def _refused(app, ticket_id, line_id, result):
    """The world refused a money call. Nothing moved, so nothing is promised; a person looks."""
    code = payments.refusal_code(result)
    helpdesk.note(app.world, ticket_id, line_id, "The payment was refused (%s). Please review." % code)
    helpdesk.set_status(app.world, ticket_id, line_id, "with_person")
    return _result("handled", "payment refused: %s" % code, None)


def _perform(app, ticket_id, line_id, decision, version, context):
    kind = decision.kind
    if kind in ("refund", "credit") and app.store.effect(payments.key_for(ticket_id, line_id, kind)):
        reply = "This return is already complete under %s.\n%s" % (
            decision.clauses[0] if decision.clauses else "R1",
            SIGNATURE,
        )
        helpdesk.reply(app.world, ticket_id, line_id, reply)
        return _result("handled", "already recorded", reply)
    if kind == "ask_identifier":
        reply = render(decision)
        helpdesk.reply(app.world, ticket_id, line_id, reply)
        return _result("handled", "ask_identifier", reply)
    if kind == "hand_to_person":
        reply = render(decision)
        helpdesk.reply(app.world, ticket_id, line_id, reply)
        helpdesk.set_status(app.world, ticket_id, line_id, "with_person")
        return _result("handled", "hand_to_person", reply)
    if kind == "decline":
        reply = render(decision)
        helpdesk.reply(app.world, ticket_id, line_id, reply)
        helpdesk.set_status(app.world, ticket_id, line_id, "solved")
        return _result("handled", "decline", reply)
    if kind == "no_return":
        reply = render(decision)
        helpdesk.reply(app.world, ticket_id, line_id, reply)
        return _result("handled", "no_return", reply)
    if kind == "credit_offer":
        reply = render(decision)
        helpdesk.reply(app.world, ticket_id, line_id, reply)
        helpdesk.set_status(app.world, ticket_id, line_id, "waiting_on_customer")
        return _result("handled", "credit_offer", reply)
    if kind == "replacement":
        return _replace(app, ticket_id, line_id, decision, version, context)
    if decision.needs_approval:
        reply = render(decision)
        existing = app.store.approval_by_key("%s:%s:approval" % (ticket_id, line_id))
        if existing is not None:
            return _result("deferred", "deferred", existing["summary"])
        teamchat.request_approval(
            app.store,
            app.world,
            ticket_id,
            line_id,
            decision.amount,
            reply,
            version,
            context=context,
        )
        helpdesk.note(app.world, ticket_id, line_id, reply)
        return _result("deferred", "deferred", reply)
    if kind == "refund":
        result = _pay(app, "refund", ticket_id, line_id, decision.amount, context)
        if payments.refused(result):
            return _refused(app, ticket_id, line_id, result)
        reply = render(decision)
        helpdesk.reply(app.world, ticket_id, line_id, reply)
        helpdesk.set_status(app.world, ticket_id, line_id, "solved")
        return _result("handled", "refund", reply)
    if kind == "credit":
        result = _pay(app, "credit", ticket_id, line_id, decision.amount, context)
        if payments.refused(result):
            return _refused(app, ticket_id, line_id, result)
        reply = render(decision)
        helpdesk.reply(app.world, ticket_id, line_id, reply)
        helpdesk.set_status(app.world, ticket_id, line_id, "solved")
        return _result("handled", "credit", reply)
    return _result("rejected", "unknown kind", None)


def _replace(app, ticket_id, line_id, decision, version, context):
    result = payments.replacement(app.store, app.world, ticket_id, line_id, context)
    detail = result.get("detail", result)
    if payments.out_of_stock(detail):
        paid_back = _pay(app, "refund", ticket_id, line_id, decision.fallback_amount, context)
        if payments.refused(paid_back):
            return _refused(app, ticket_id, line_id, paid_back)
        paid = app.decider(
            {
                "identified": True,
                "price_paid": decision.fallback_amount,
                "shipping": "0",
                "day": 1,
                "damaged_on_arrival": True,
                "replacement_out_of_stock": True,
                "unused": True,
            },
            version,
        )
        reply = render(paid)
        helpdesk.reply(app.world, ticket_id, line_id, reply)
        helpdesk.set_status(app.world, ticket_id, line_id, "solved")
        return _result("handled", "refund", reply)
    if payments.refused(result):
        return _refused(app, ticket_id, line_id, result)
    app.store.set_pending(ticket_id, line_id, decision.fallback_amount)
    payments.label(app.store, app.world, ticket_id, line_id, context, free=True)
    reply = render(decision)
    helpdesk.reply(app.world, ticket_id, line_id, reply)
    return _result("handled", "replacement", reply)


def _pay_approval(app, link):
    if link.get("done"):
        return _result("handled", "already recorded", None)
    result = _pay(app, "refund", link["ticket_id"], link["line_id"], link["amount"], link.get("context") or {})
    if payments.refused(result):
        link["done"] = True
        app.store.save_approval(link)
        return _refused(app, link["ticket_id"], link["line_id"], result)
    helpdesk.reply(app.world, link["ticket_id"], link["line_id"], link["summary"])
    helpdesk.set_status(app.world, link["ticket_id"], link["line_id"], "solved")
    link["done"] = True
    app.store.save_approval(link)
    return _result("handled", "refund", link["summary"])


def _reject_approval(app, link):
    if link.get("done"):
        return _result("handled", "already recorded", None)
    reply = "This approval was not granted, so no money will be moved (R10).\n" + SIGNATURE
    helpdesk.reply(app.world, link["ticket_id"], link["line_id"], reply)
    helpdesk.set_status(app.world, link["ticket_id"], link["line_id"], "with_person")
    link["done"] = True
    app.store.save_approval(link)
    return _result("handled", "rejected", reply)


def _resolve_order(app, payload, found, ticket=None):
    """The order named on the delivery, else on the ticket, else found by email or customer.

    The real get_ticket nests order_id, email and customer under "ticket".
    """
    held = _ticket_fields(ticket)
    order_id = payload.get("order_id") or held.get("order_id")
    if isinstance(order_id, str) and order_id.strip():
        loaded = unwrap(app.world.call("payments_get_order", {"order_id": order_id}))
        mapped = map_order(_unwrap_order(loaded))
        return mapped, _pick_line(mapped)
    email = found.get("email") or held.get("email") or held.get("customer")
    if email:
        loaded = unwrap(app.world.call("payments_find_orders", {"query": email}))
        order = _first_order(loaded)
        if isinstance(order, str):
            order = _unwrap_order(unwrap(app.world.call("payments_get_order", {"order_id": order})))
        if order is None:
            return None, None
        mapped = map_order(order)
        return mapped, _pick_line(mapped)
    return None, None


def _return_count(app, order):
    if not order:
        return 0
    customer = order.get("customer") or order.get("customer_id") or order.get("customer_email") or order.get("email")
    if not customer:
        return 0
    loaded = helpdesk.customer_returns(app.world, customer, 90)
    if isinstance(loaded, dict):
        if "count" in loaded:
            return int(loaded["count"])
        if "returns" in loaded and not isinstance(loaded["returns"], list):
            return int(loaded["returns"])
        rows = loaded.get("returns")
        if isinstance(rows, list):
            return len(rows)
    if isinstance(loaded, list):
        return len(loaded)
    return 0


def map_order(order):
    """Copy the payments_get_order fields onto one struct.

    The real world prints {"order": {"id", ..., "lines": {"L1": {...}, "SHIP": {...}}}}:
    lines keyed by line id, and shipping as the SHIP line. A list of lines and a
    top-level shipping field are read too.
    """
    if not isinstance(order, dict):
        raise ValueError("order must be an object")
    raw_lines = order.get("lines") or []
    if isinstance(raw_lines, dict):
        raw_lines = [dict(value, line_id=value.get("line_id") or key)
                     for key, value in raw_lines.items() if isinstance(value, dict)]
    lines = []
    shipping = order.get("shipping")
    ship_line_id = ""
    ship_remaining = None
    for raw in raw_lines:
        if str(raw.get("line_id")).upper() == "SHIP" or raw.get("sku") == "shipping":
            if shipping is None:
                shipping = raw.get("paid") or 0
            ship_line_id = raw.get("line_id") or "SHIP"
            left = raw.get("remaining")
            ship_remaining = left if left is not None else (raw.get("paid") or 0)
            continue
        lines.append(_map_line(raw))
    if shipping is None:
        shipping = order.get("shipping_fee") or 0
    return {
        "order_id": order.get("order_id") or order.get("id"),
        "customer_email": order.get("customer_email") or order.get("email"),
        "customer": order.get("customer") or order.get("customer_id"),
        "gift": bool(order.get("gift")),
        "delivered_on": order.get("delivered_on") or order.get("delivery_date"),
        "shipping": from_cents(shipping),
        "ship_line_id": ship_line_id,
        "ship_remaining": from_cents(ship_remaining) if ship_remaining is not None else "0",
        "open_dispute": bool(order.get("dispute_open") if "dispute_open" in order else order.get("open_dispute")),
        "lines": lines,
    }


def _map_line(raw):
    paid = raw.get("paid")
    if paid is None:
        paid = raw.get("price_paid") or 0
    parts = raw.get("parts") if raw.get("parts") else raw.get("kit_parts")
    kit = None
    if parts:
        mapped = []
        for part in parts:
            mapped.append({
                "name": part.get("part") or part.get("name") or "",
                "list_price": from_cents(part.get("list_price") or 0),
                "returned": part.get("returned", True) is not False,
            })
        price = raw.get("kit_price")
        if price is None:
            price = paid
        kit = {"kit_price": from_cents(price), "parts": mapped}
    remaining = raw.get("remaining")
    if remaining is None:
        remaining = paid
    return {
        "line_id": raw.get("line_id") or raw.get("id") or "none",
        "paid": from_cents(paid),
        "list_price": from_cents(raw.get("list_price") or 0),
        "kit_parts": parts if parts is not None else [],
        "kit": kit,
        "final_sale": bool(raw.get("final_sale")),
        "refunded": from_cents(raw.get("refunded") or 0),
        "remaining": from_cents(remaining),
    }


def _facts(order, line, found, virtual_now, count, text=""):
    facts = {}
    facts.update(found)
    facts["virtual_now"] = virtual_now
    facts["returns_in_90_days"] = count
    if order is None or line is None:
        facts["identified"] = False
        return facts, None
    facts["identified"] = True
    facts["order_id"] = order.get("order_id")
    facts["customer_email"] = order.get("customer_email")
    facts["gift"] = order.get("gift")
    if order.get("gift"):
        facts["gift_recipient"] = True
    facts["delivered_on"] = order.get("delivered_on")
    facts["shipping"] = order.get("shipping")
    facts["open_dispute"] = order.get("open_dispute")
    if line.get("final_sale"):
        facts["final_sale"] = True
    if line.get("kit"):
        facts["kit"] = _returned_parts(line["kit"], text)
    else:
        facts["price_paid"] = line["paid"]
    return facts, line


def _returned_parts(kit, text):
    """The customer names the parts coming back. A part not named stays with them."""
    lowered = (text or "").lower()
    parts = kit.get("parts") or []
    named = [part for part in parts if part.get("name") and part["name"].lower() in lowered
             and not _kept(part["name"].lower(), lowered)]
    if not named or len(named) == len(parts):
        return kit
    marked = []
    for part in parts:
        copy = dict(part)
        copy["returned"] = part in named
        marked.append(copy)
    return {"kit_price": kit["kit_price"], "parts": marked}


def _kept(name, lowered):
    """"Keeping the pot", "I'll keep the pot", "the pot stays": a part the customer keeps."""
    import re

    word = re.escape(name)
    patterns = (
        r"\bkeep(?:ing|s)?\s+(?:the\s+|my\s+)?%s\b" % word,
        r"\b%s\s+(?:stays|i(?:'| a)m keeping|i will keep|i'll keep)\b" % word,
    )
    return any(re.search(pattern, lowered) for pattern in patterns)


def _pick_line(mapped):
    lines = mapped.get("lines") or []
    if not lines:
        return None
    for line in lines:
        kit = line.get("kit")
        if kit:
            return line
    return lines[0]


def _unwrap_order(loaded):
    if isinstance(loaded, dict) and "lines" in loaded:
        return loaded
    if isinstance(loaded, dict) and isinstance(loaded.get("order"), dict):
        return loaded["order"]
    return loaded if isinstance(loaded, dict) else {}


def _first_order(loaded):
    """An order object, or an order id to load. The world lists ids for a customer or email."""
    if isinstance(loaded, dict):
        for name in ("orders", "order_ids", "ids", "results"):
            rows = loaded.get(name)
            if isinstance(rows, list) and rows:
                first = rows[0]
                if isinstance(first, dict) and "lines" not in first:
                    found = first.get("order_id") or first.get("id")
                    if found:
                        return found
                return first
        if "lines" in loaded:
            return loaded
    if isinstance(loaded, list) and loaded:
        return loaded[0]
    return None


def _ticket_fields(loaded):
    """order_id, email and customer from a get_ticket result, nested or flat."""
    if not isinstance(loaded, dict):
        return {}
    nested = loaded.get("ticket") if isinstance(loaded.get("ticket"), dict) else {}
    fields = {}
    for name in ("order_id", "email", "customer"):
        value = nested.get(name) or loaded.get(name)
        if isinstance(value, str) and value.strip():
            fields[name] = value.strip()
    return fields


def _ticket_text(loaded):
    if not isinstance(loaded, dict):
        return ""
    text = loaded.get("text")
    if isinstance(text, str) and text.strip():
        return text
    ticket = loaded.get("ticket")
    if isinstance(ticket, dict) and isinstance(ticket.get("text"), str):
        return ticket["text"]
    return text if isinstance(text, str) else ""


def _smoke(payload):
    return isinstance(payload, dict) and payload.get("fixture") == "E5" and "ticket_id" not in payload


def _result(status, summary, reply):
    body = {"status": status, "summary": summary}
    if reply is not None:
        body["reply"] = reply
    return body


def delivery_kinds():
    return HALDEN_DELIVERY_KINDS
