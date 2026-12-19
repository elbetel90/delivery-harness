"""Persist a view payload. There is no read_brief tool and no action list.

The raw document is stored on the run. It is not written to the log.
"""

import json


def apply_view(connection, run_id, payload):
    """Store view and return the people listed by id and display_name."""
    if not isinstance(payload, dict):
        raise ValueError("view payload must be an object")
    raw = payload
    # The real world answers {"ok", "data": {..., "personas": [...]}}.
    if isinstance(payload.get("data"), dict) and "people" not in payload:
        payload = payload["data"]
    people = payload.get("people")
    if people is None:
        people = payload.get("personas")
    if people is None:
        people = []
    if not isinstance(people, list):
        raise ValueError("people must be a list")
    listed = [_person(person) for person in people]
    clock = payload.get("virtual_now")
    if clock is None and isinstance(payload.get("run"), dict):
        clock = payload["run"].get("clock_origin")
    if not isinstance(clock, str) or clock.strip() == "":
        clock = None
    document = {
        "people": listed,
        "phase": payload.get("phase") or _real_phase(payload),
        "brief": payload.get("brief") if "brief" in payload else payload.get("scenario"),
        "raw": raw,
    }
    connection.execute(
        "UPDATE runs SET virtual_now = COALESCE(?, virtual_now), view_document = ? "
        "WHERE run_id = ?",
        (clock, json.dumps(document), run_id),
    )
    connection.commit()
    return listed


def list_people(connection, run_id):
    """Return people from the stored view document."""
    row = connection.execute(
        "SELECT view_document FROM runs WHERE run_id = ?",
        (run_id,),
    ).fetchone()
    if row is None or row["view_document"] is None:
        return []
    document = json.loads(row["view_document"])
    return document.get("people") or []


def stored_document(connection, run_id):
    row = connection.execute(
        "SELECT view_document, virtual_now FROM runs WHERE run_id = ?",
        (run_id,),
    ).fetchone()
    if row is None:
        raise ValueError("run not found")
    document = json.loads(row["view_document"]) if row["view_document"] else None
    return {"virtual_now": row["virtual_now"], "document": document}


def _person(person):
    if not isinstance(person, dict):
        raise ValueError("person must be an object")
    return {
        "id": person.get("id"),
        "display_name": person.get("display_name"),
        "role": person.get("role"),
        "suggested_questions": person.get("suggested_questions"),
    }


def _real_phase(payload):
    """The real view keeps the phase at data.run.phase.id."""
    run = payload.get("run")
    if isinstance(run, dict) and isinstance(run.get("phase"), dict):
        return run["phase"].get("id")
    return None
