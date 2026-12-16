"""Run one discover job: view, questions, mold, then the stage job.

Planner output is stored as data. It is not executed.
"""

import json

from harness.discovery.catalog import CATALOG, without_rule_ids
from harness.discovery.generic import select_planner
from harness.discovery.mold_writer import write_mold
from harness.front_door.queue import enqueue
from harness.orders import transition
from harness.questions import list_questions
from harness.world.ask import ask
from harness.world.view import apply_view

CAP = 60


def run_discover(connection, order_id, client, planner=None, defaults=None, services=None):
    """Discover for one order. A non-https mcp_url never calls view.

    services, when given, is the world's own tool list (names and argument
    schemas) and is stored in the mold so the builder calls the real API.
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
        plan = select_planner(people)
        planner = _fixed_plan(plan)
        if defaults is None and plan is not None and _is_generic(plan):
            defaults = without_rule_ids(CATALOG)
    if defaults is None:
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
    _write(connection, order, asked, defaults, services)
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


def _is_generic(plan):
    if not plan:
        return False
    return plan[0]["question"] == "What do you decide?"


def _write(connection, order, asked, defaults, services=None):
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
    rules = json.dumps({"text": order["request_text"]})
    write_mold(
        order["product_id"],
        "1",
        rules,
        services or "services named by the factory contract guide",
        "success not yet stated",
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
