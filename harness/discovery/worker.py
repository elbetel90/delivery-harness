"""Run one discover job: view, questions, mold, then the stage job.

Planner output is stored as data. It is not executed.
"""

import json

from harness.discovery.catalog import CATALOG
from harness.discovery.question_plan import matched_questions
from harness.discovery.understanding import UnderstandingPlanner, uninformative
from harness.discovery.mold_writer import write_mold
from harness.discovery.samples import app_tools, sample_results
from harness.front_door.queue import enqueue
from harness.orders import transition
from harness.questions import list_questions
from harness.world.ask import ask
from harness.world.view import apply_view

CAP = 60


def run_discover(connection, order_id, client, planner=None, defaults=None, services=None, assess=None):
    """Discover for one order. A non-https mcp_url never calls view.

    services, when given, is the world's own tool list (names and argument
    schemas) and is stored in the mold so the builder calls the real API.
    assess, when given, judges after each round whether the business is
    understood well enough to build (see harness.discovery.understanding).
    """
    order = _order(connection, order_id)
    if order["state"] == "queued":
        transition(order_id, "discovering", "discover", None, connection)
        connection.commit()
    if not str(order["mcp_url"]).startswith("https://"):
        return {"view_called": False, "questions": 0}
    payload = client.call("view", {}, "factory")
    people = apply_view(connection, order["run_id"], payload)
    connection.commit()
    if planner is None:
        plan = matched_questions(people)
        if plan is not None:
            planner = _fixed_plan(plan)
        else:
            # Not the Halden people: keep asking until the business is understood.
            planner = UnderstandingPlanner(
                lambda: _asked_so_far(connection, order_id),
                request=order["request_text"],
                brief=_brief(payload),
                services=services,
                assess=assess,
                cap=CAP,
            )
    early = None
    if isinstance(planner, UnderstandingPlanner):
        # Real results first, so the questions are about rules, not about field names.
        early = _sample(client, services, [order["request_text"], _brief(payload)])
        planner.samples = early.get("samples") or {}
    if defaults is None and not isinstance(planner, UnderstandingPlanner):
        defaults = CATALOG
    asked = []
    while len(asked) < CAP:
        step = planner(people, asked)
        batch = step.get("questions") or []
        if step.get("enough") and not batch:
            break
        if not batch:
            break
        for item in batch:
            if len(asked) >= CAP:
                break
            try:
                ask(
                    client,
                    connection,
                    order_id,
                    item["persona_id"],
                    item["question"],
                )
            except Exception as exc:
                # One refused question does not end discovery; a cap does.
                connection.rollback()
                print("ask failed persona=%s error=%s" % (item["persona_id"], str(exc)[:80]), flush=True)
                asked.append(item)
                if "cap" in str(exc).lower() or "limit" in str(exc).lower():
                    break
                continue
            connection.commit()
            asked.append(item)
        if step.get("enough"):
            break
    success = "success not yet stated"
    understanding = _understanding(planner)
    if isinstance(planner, UnderstandingPlanner):
        planner.finish(len(asked))
        understanding = _understanding(planner)
        answers = _asked_so_far(connection, order_id)
        texts = [order["request_text"], _brief(payload)] + [item["answer"] for item in answers]
        sampled = _merge(early, _sample(client, services, texts))
        services = _client_services(services, sampled)
        understanding["gaps"] = _gaps(planner.understanding, sampled)
        if defaults is None:
            defaults = client_decisions(planner.understanding, answers)
        success = client_success(planner.understanding, answers) or success
    _write(connection, order, asked, defaults, services, understanding, success)
    transition(order_id, "building", "build", None, connection)
    connection.commit()
    enqueue(connection, order_id, "build")
    return {"view_called": True, "questions": len(asked)}


def _fixed_plan(plan):
    sent = {"done": False}

    def planner(people, asked):
        if sent["done"]:
            return {"enough": True, "questions": []}
        sent["done"] = True
        return {"enough": True, "questions": plan}

    return planner


def _asked_so_far(connection, order_id):
    return [
        {"persona_id": row["persona_id"], "question": row["question"], "answer": row["answer"]}
        for row in list_questions(order_id, connection)
    ]


BRIEF_FIELDS = ("brief", "instruction_md", "instructions", "description")


def _brief(payload):
    """The scenario's brief text. The real view gives it as scenario.instruction_md."""
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    if not isinstance(data, dict):
        return ""
    for holder in (data.get("scenario"), data):
        if not isinstance(holder, dict):
            continue
        for field in BRIEF_FIELDS:
            value = holder.get(field)
            if isinstance(value, str) and value.strip():
                return value
    return ""


def _understanding(planner):
    """What the understanding loop concluded, for the mold. None for a fixed plan."""
    if not isinstance(planner, UnderstandingPlanner):
        return None
    return {
        "understanding": planner.understanding,
        "stopped_because": planner.stopped_because,
        "rounds": planner.round,
    }


def _sample(client, services, texts):
    try:
        return sample_results(client, services, texts)
    except Exception as exc:
        print("sampling failed error=%s" % str(exc)[:80], flush=True)
        return {"samples": {}, "calls": 0, "not_sampled": []}


def _merge(early, later):
    """Both sampling passes; the answers may name ids the request did not."""
    samples = dict((early or {}).get("samples") or {})
    for name, found in (later.get("samples") or {}).items():
        samples.setdefault(name, found)
    missing = [name for name in later.get("not_sampled") or [] if name not in samples]
    return {"samples": samples, "not_sampled": missing,
            "calls": (early or {}).get("calls", 0) + later.get("calls", 0)}


def _client_services(services, sampled):
    """The tools the app may call, with real results from the practice copy."""
    document = {"source": "tools/list with the factory token", "tools": app_tools(services)}
    if isinstance(services, str):
        try:
            parsed = json.loads(services)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict) and parsed.get("source"):
            document["source"] = parsed["source"]
    document["samples"] = sampled.get("samples") or {}
    document["samples_note"] = (
        "Real results of the read tools on the practice copy, inner result only (the world "
        "wraps each in the envelope and call record). Field names and values here are the "
        "real ones; a field not shown may still exist on other records.")
    return json.dumps(document)


SAFE_DEFAULT = ("Until a person answers: when information the app needs is missing, ask the "
                "customer for it; otherwise pass the ticket to a person and move no money.")


def client_decisions(understanding, answers):
    """Decisions from what this client's people said, never another client's catalog.

    Each understood fact is a decision with its source. Each open question is a
    marked default with the safe course. Without an understanding (the model
    was not available) every informative answer is a decision.
    """
    decisions = []
    facts = (understanding or {}).get("understood") or []
    for index, fact in enumerate(facts, 1):
        decisions.append({"question_id": "U%d" % index, "statement": fact["fact"],
                          "reason": "stated by %s" % (fact.get("source") or "the request"),
                          "is_default": False})
    for index, item in enumerate((understanding or {}).get("open_questions") or [], 1):
        default = item.get("default") if isinstance(item.get("default"), str) else ""
        decisions.append({"question_id": "O%d" % index,
                          "statement": "Open: %s Until a person answers: %s" % (
                              item["question"], default.strip() or SAFE_DEFAULT),
                          "reason": item.get("why") or "nobody has said yet", "is_default": True})
    if not facts:
        for index, item in enumerate(answers, 1):
            if item.get("answer") and not uninformative(item["answer"]):
                decisions.append({"question_id": "A%d" % index, "statement": item["answer"],
                                  "reason": "stated by %s" % item.get("persona_id"),
                                  "is_default": False})
    if not decisions:
        decisions.append({"question_id": "O1", "statement": SAFE_DEFAULT,
                          "reason": "nobody answered", "is_default": True})
    return decisions


def client_success(understanding, answers):
    """The client's own success measure, from the understanding or else the answers."""
    for fact in (understanding or {}).get("understood") or []:
        if "success" in fact["fact"].lower():
            return fact["fact"]
    for item in answers:
        answer = item.get("answer") or ""
        if "success" in item.get("question", "").lower() and answer and not uninformative(answer):
            return answer
    return None


def _gaps(understanding, sampled):
    """What the builder must not guess: open questions and read tools with no real result."""
    gaps = [item["question"] for item in (understanding or {}).get("open_questions") or []]
    for name in sampled.get("not_sampled") or []:
        gaps.append("No real result of %s was seen: read only fields the result has, and "
                    "treat a missing field as unknown, never as a value." % name)
    return gaps


def _write(connection, order, asked, defaults, services=None, understanding=None,
           success="success not yet stated"):
    answers = []
    stored = list_questions(order["order_id"], connection)
    by_question = {}
    for item in asked:
        by_question[item["question"]] = item.get("question_id")
    for item in stored:
        entry = {
            "persona": item["persona_id"],
            "question": item["question"],
            "answer": item["answer"],
        }
        question_id = by_question.get(item["question"])
        if question_id:
            entry["question_id"] = question_id
        answers.append(entry)
    document = {"text": order["request_text"]}
    if understanding is not None:
        document["discovery"] = understanding
    rules = json.dumps(document)
    write_mold(
        order["product_id"],
        "1",
        rules,
        services or "services named by the factory contract guide",
        success,
        answers,
        list(defaults),
        connection,
    )


def _order(connection, order_id):
    row = connection.execute(
        "SELECT orders.order_id, orders.state, orders.product_id, orders.run_id, "
        "orders.request_text, runs.mcp_url "
        "FROM orders JOIN runs ON orders.run_id = runs.run_id "
        "WHERE orders.order_id = ?",
        (order_id,),
    ).fetchone()
    if row is None:
        raise ValueError("order not found")
    return {
        "order_id": row["order_id"],
        "state": row["state"],
        "product_id": row["product_id"],
        "run_id": row["run_id"],
        "request_text": row["request_text"] or "",
        "mcp_url": row["mcp_url"],
    }
