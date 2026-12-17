"""Real results from the world's read tools, for the builder.

tools/list gives each tool's arguments but never what it returns, so a builder
guesses field names (deposit_held for deposit_cents) and values. Before the
mold is written, discovery calls the read tools with the factory token, which
reaches the practice copy only. It starts from ids the request, the brief or
the people mention (worked examples such as TK-101), then follows ids found in
each result. Tools that change something are never called.
"""

import json
import re

from harness.discovery.understanding import changing_tools
from harness.world.client import FACTORY_ONLY

FACTORY_TOOLS = tuple(FACTORY_ONLY) + ("view",)
CALL_BUDGET = 30
PER_TOOL = 3
RESULT_CHARS = 4000
_ID = re.compile(r"\b[A-Z]{2,5}-?\d{2,6}\b")
_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
_NUMBER_DEFAULTS = {"days": 60, "limit": 10, "page": 1}


def app_tools(services):
    """The services' tools without the factory's own: the ones the app may call."""
    tools = _tools(services)
    return [tool for tool in tools if str(tool.get("name")) not in FACTORY_TOOLS]


def read_tools(services):
    changing = set(changing_tools(services))
    return [tool for tool in app_tools(services) if tool.get("name") not in changing]


def seed_values(texts):
    """Ids and emails mentioned in the request, the brief and the answers."""
    found = {"id": [], "email": []}
    for text in texts:
        if not isinstance(text, str):
            continue
        for value in _EMAIL.findall(text):
            _add(found["email"], value)
        for value in _ID.findall(text):
            _add(found["id"], value)
    return found


def sample_results(client, services, texts, budget=CALL_BUDGET):
    """{tool: [{"arguments", "result"} ...]} for the read tools that answered."""
    pool = {}
    seeds = seed_values(texts)
    tools = read_tools(services)
    samples = {}
    tried = set()
    calls = 0
    progress = True
    while progress and calls < budget:
        progress = False
        for tool in tools:
            name = tool["name"]
            if len(samples.get(name, [])) >= PER_TOOL:
                continue
            for arguments in _argument_sets(tool, pool, seeds):
                key = (name, json.dumps(arguments, sort_keys=True))
                if key in tried or calls >= budget:
                    continue
                tried.add(key)
                calls += 1
                try:
                    raw = client.call(name, arguments, "factory")
                except Exception:
                    continue
                ok, value = read_result(raw)
                if not ok:
                    continue
                samples.setdefault(name, []).append({"arguments": arguments, "result": _trim(value)})
                _harvest(value, pool)
                progress = True
                break
    return {"samples": samples, "calls": calls,
            "not_sampled": [tool["name"] for tool in tools if tool["name"] not in samples]}


def read_result(raw):
    """(ok, result) from any of the world's forms: envelope, call record, bare."""
    value = raw
    if isinstance(value, dict) and "ok" in value and ("data" in value or "error" in value):
        if value.get("ok") is False or value.get("error"):
            return False, value.get("error")
        value = value.get("data")
    if isinstance(value, dict) and "response" in value and "status" in value:
        if str(value.get("status")).lower() != "ok":
            return False, value.get("response")
        value = value.get("response")
    if isinstance(value, dict) and isinstance(value.get("error"), str) and len(value) <= 3:
        return False, value
    return value is not None, value


def _argument_sets(tool, pool, seeds):
    """Candidate argument dicts, most specific first. Every required argument gets a value."""
    schema = tool.get("input_schema") or {}
    properties = schema.get("properties") or {}
    required = list(tool.get("required") or schema.get("required") or [])
    if not required:
        return [{}]
    choices = []
    for name in required:
        values = _values_for(name, properties.get(name) or {}, pool, seeds)
        if not values:
            return []
        choices.append((name, values[:4]))
    sets = []
    for index in range(max(len(values) for _name, values in choices)):
        sets.append({name: values[min(index, len(values) - 1)] for name, values in choices})
    return sets


def _values_for(name, schema, pool, seeds):
    lowered = name.lower()
    kind = schema.get("type")
    if kind in ("integer", "number") or (kind is None and lowered in _NUMBER_DEFAULTS):
        return [_NUMBER_DEFAULTS.get(lowered, 30)]
    if kind == "boolean":
        return [False]
    values = []
    for value in pool.get(lowered, []):
        _add(values, value)
    stem = lowered.rsplit("_", 1)[0] if "_" in lowered else lowered
    for key, found in sorted(pool.items()):
        if key != lowered and key.startswith(stem):
            for value in found:
                _add(values, value)
    if "email" in lowered or lowered in ("query", "q", "search"):
        for value in pool.get("email", []) + seeds["email"]:
            _add(values, value)
    if lowered.endswith("id") or lowered.endswith("_ref") or lowered in ("query", "q", "search", "number"):
        for value in pool.get("id", []) + seeds["id"]:
            _add(values, value)
    return values


def _harvest(value, pool, depth=0):
    """Remember every short string under an id-like or email key, by its key."""
    if depth > 6:
        return
    if isinstance(value, dict):
        for key, item in value.items():
            lowered = str(key).lower()
            if isinstance(item, str) and item and len(item) <= 80 and (
                    lowered == "id" or lowered.endswith("_id") or lowered.endswith("_ref")
                    or lowered == "email" or lowered.endswith("_email")):
                _add(pool.setdefault(lowered, []), item)
            else:
                _harvest(item, pool, depth + 1)
    elif isinstance(value, list):
        for item in value[:10]:
            _harvest(item, pool, depth + 1)


def _trim(value):
    text = json.dumps(value, sort_keys=True)
    if len(text) <= RESULT_CHARS:
        return value
    return {"truncated": text[:RESULT_CHARS]}


def _tools(services):
    if isinstance(services, str):
        try:
            services = json.loads(services)
        except ValueError:
            return []
    if isinstance(services, dict):
        services = services.get("tools")
    return [tool for tool in services or [] if isinstance(tool, dict) and tool.get("name")]


def _add(values, value):
    if value not in values:
        values.append(value)
