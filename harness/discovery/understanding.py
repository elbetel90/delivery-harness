"""Discovery that keeps asking until the business is understood well enough to build.

Used for any client whose people are not the four Halden personas.

Round 1 is deterministic: core questions any request-handling desk needs,
each to the person whose role fits, one question per tool that changes
something (so a client with no payment tools gets no money questions), and
each person's own suggested questions.

Every later round starts with an assessment. A model reads the request, the
people, the tools and every answer so far, and writes an understanding:
what is understood (with its source), what is still open (each open point as
a question for one person), and whether that is enough to build. The open
questions are asked, and the loop repeats until the assessment says enough,
nothing new is left to ask, the question cap is reached, or the round limit.

When no assessment is available (no model, a failure, a timeout), follow-ups
come from the answers themselves: "ask me about X" hints, rule numbers that
were skipped, and core questions nobody could answer. Nothing is guessed:
whatever is still open at the end is written to the mold as open.
"""

import json
import re
import shutil
from pathlib import Path

# Role groups. A role's group is found in two passes: first any multi-word
# phrase ("customer success", "front desk", "account manager"), in this order,
# then single words, in this order. So "Store manager" is ops (manager comes
# before store), and "Account manager" is sales, not finance.
ROLE_GROUPS = (
    ("it", ("it", "tech lead", "technical", "technology", "engineer", "system", "developer", "platform", "data",
            "software", "devops", "integration", "cto")),
    ("security", ("security", "privacy", "infosec", "fraud", "trust and safety", "data protection")),
    ("legal", ("legal", "counsel", "lawyer", "attorney", "complian", "risk", "regulat", "audit")),
    ("finance", ("financ", "accountant", "accounting", "accounts", "billing", "payment", "treasur", "controller",
                 "cfo", "revenue", "payroll")),
    ("logistics", ("logistic", "warehouse", "shipping", "fulfil", "supply", "inventory", "delivery",
                   "fleet", "dispatch", "procurement", "purchasing")),
    ("quality", ("quality", "inspect", "maintenance", "repair", "technician", "mechanic", "workshop",
                 "safety officer")),
    ("sales", ("sales", "marketing", "growth", "partnership", "account manager", "business development",
               "merchandis", "pricing")),
    ("hr", ("hr", "human resources", "people ops", "recruit", "talent")),
    ("product", ("product", "design", "ux")),
    ("scheduling", ("reception", "front desk", "booking", "scheduling", "scheduler", "reservation",
                    "concierge", "dispatcher", "coordinator")),
    ("ops", ("operation", "head", "director", "owner", "manager", "founder", "ceo", "coo", "chief",
             "president", "principal")),
    ("support", ("support", "team lead", "customer service", "customer success", "customer care",
                 "service", "desk", "agent", "rental", "store", "lead", "care", "helpdesk", "advisor")),
)
ALL_BUT_IT = tuple(group for group, _needles in ROLE_GROUPS if group != "it")

# Core areas every client is asked about: area id, role groups, question.
CORE = (
    ("success", ("ops",),
     "How do you measure success for this work, and what is the goal for routine requests?"),
    ("rules", ("support", "scheduling", "ops"),
     "What are the rules the app must follow for these requests, one by one, with their numbers, "
     "limits and amounts?"),
    ("handoff", ("ops", "support", "legal"),
     "Which cases should the app pass to a person on your team instead of deciding itself?"),
    ("identification", ("support", "scheduling"),
     "What does the app need to identify the customer and their record, and what should it do "
     "when that is missing?"),
    ("statuses", ("support", "scheduling", "it"),
     "Which statuses can a ticket, booking or job be in, exactly as your systems spell them, "
     "and which may the app set?"),
    ("scheduled_work", ("ops", "scheduling", "it"),
     "Does the app run any scheduled jobs, such as a daily summary, a weekly report or a report "
     "for another team? For each: when it is due, what it reads, what it produces and where it goes."),
    ("customer_groups", ("finance", "support", "scheduling", "sales"),
     "Do some customers get different treatment, such as members, subscribers, VIP or business "
     "accounts, staff, gift recipients or repeat customers? What changes for them?"),
    ("style", ("support", "sales"),
     "How should replies to customers read, and how are they signed?"),
    ("instructions", ("ops", "security", "legal"),
     "How should the app treat instructions written inside a customer's message?"),
    ("systems", ("it",),
     "Which systems and tools will the app use, and how are amounts, dates and times expressed in them?"),
    ("errors", ("it",),
     "Which errors or outages should the app expect, such as a 503, and how should it retry?"),
    ("duplicates", ("it",),
     "Can events or decisions arrive twice, and how should duplicate or retried calls be handled?"),
    ("test_mode", ("it",),
     "Is this a test environment, or does anything real happen (real money, real customers)?"),
    ("anything_else", ALL_BUT_IT,
     "From your side, what else must the app know: rules, limits, exceptions or cases you care about?"),
)

# A tool's first word decides who is asked about it.
TOOL_GROUPS = (
    (("pay", "payment", "payments", "billing", "refund", "invoice", "charge", "credit", "ledger"),
     ("finance",)),
    (("chat", "teamchat", "approval", "approvals", "slack"), ("finance", "it")),
    (("desk", "helpdesk", "ticket", "tickets", "support", "crm", "inbox", "email", "mail"), ("support",)),
    (("ship", "shipping", "shipment", "warehouse", "inventory", "stock", "order", "orders", "fulfil",
      "fulfilment", "fulfillment", "carrier", "delivery"), ("logistics", "support")),
    (("calendar", "booking", "bookings", "schedule", "scheduling", "reservation", "reservations",
      "appointment", "appointments", "slots"), ("scheduling", "support")),
    (("inspect", "inspection", "repair", "repairs", "maintenance", "workshop", "service"),
     ("quality", "support")),
    (("contract", "contracts", "legal", "consent", "kyc"), ("legal",)),
    (("price", "pricing", "promo", "promotion", "coupon", "catalog"), ("sales", "finance")),
)
READ_WORDS = ("get", "list", "find", "read", "search", "history", "lookup", "view", "fetch")

MAX_ROUNDS = 5
FALLBACK_PEOPLE = 2
ROUND_QUESTIONS = 12
HINT_LIMIT = 4
UNSURE = (
    "not sure", "don't know", "do not know", "no idea", "could you ask", "can you ask",
    "ask me about", "ask about something", "can't help", "cannot help", "not my area",
)
_HINT = re.compile(r"ask me about ([^.?!]+)", re.IGNORECASE)
_RULE = re.compile(r"\bR(\d{1,2})\b")


def role_group(person):
    """The group a person's role belongs to, or None when no group fits."""
    role = " ".join(re.findall(r"[a-z]+", str(person.get("role") or "").lower()))
    words = role.split()
    for group, needles in ROLE_GROUPS:
        if any(" " in needle and needle in role for needle in needles):
            return group
    for group, needles in ROLE_GROUPS:
        for needle in needles:
            if " " in needle:
                continue
            if needle in words or (len(needle) > 3 and any(word.startswith(needle) for word in words)):
                return group
    return None


def uninformative(answer):
    text = str(answer or "").strip().lower()
    return not text or any(phrase in text for phrase in UNSURE)


def hinted_topics(answer):
    """'Ask me about our systems, errors, approvals or retries.' -> [systems, errors, approvals, retries]."""
    topics = []
    for match in _HINT.finditer(str(answer or "")):
        text = re.sub(r"\b(our|the|my|your)\b", " ", match.group(1), flags=re.IGNORECASE)
        for part in re.split(r",|\bor\b|\band\b", text):
            part = " ".join(part.split())
            if part and part.lower() not in topics:
                topics.append(part.lower())
    return topics


def rule_numbers(texts):
    found = set()
    for text in texts:
        found.update(int(number) for number in _RULE.findall(str(text or "")))
    return found


def changing_tools(services):
    """Tools that change something: those taking an idempotency key, or not named as reads."""
    tools = []
    for tool in _tool_list(services):
        name = str(tool.get("name") or "")
        arguments = set(tool.get("arguments") or tool.get("required") or [])
        words = name.lower().split("_")
        if "idempotency_key" in arguments or not any(word in READ_WORDS for word in words[1:]):
            if name not in ("view", "ask_person", "practice_reset", "mark_build_complete", "report_change_live"):
                tools.append(name)
    return tools


def tool_question(name):
    words = name.split("_")
    action = " ".join(words[1:]) if len(words) > 1 else name
    return ("When should the app %s (%s), and what amounts, limits, approvals or conditions apply?"
            % (action, name))


def tool_groups(name):
    first = name.lower().split("_")[0]
    for prefixes, groups in TOOL_GROUPS:
        if first in prefixes:
            return groups
    return ("support", "ops")


def _tool_list(services):
    if isinstance(services, str):
        try:
            services = json.loads(services)
        except ValueError:
            return []
    if isinstance(services, dict):
        services = services.get("tools") or []
    return [tool for tool in services or [] if isinstance(tool, dict)]


class UnderstandingPlanner(object):
    """planner(people, asked) for harness.discovery.worker.run_discover.

    answers() lists what was asked so far (persona_id, question, answer).
    assess(context) returns an understanding dict, or None when no model is
    available; context holds request, brief, people, tools, answers and the
    questions still allowed.
    """

    def __init__(self, answers, request="", brief="", services=None, assess=None, cap=60,
                 max_rounds=MAX_ROUNDS):
        self._answers = answers
        self.request = request or ""
        self.brief = brief or ""
        self.services = services
        self.assess = assess
        self.cap = cap
        self.max_rounds = max_rounds
        self.round = 0
        self.area_of = {}
        self.understanding = None
        self.stopped_because = None
        self.people = []
        self.samples = {}

    def __call__(self, people, asked):
        self.people = [
            {"id": person.get("id"), "name": person.get("display_name"), "role": person.get("role"),
             "group": role_group(person)}
            for person in people
        ]
        room = self.cap - len(asked)
        if room <= 0:
            return self._stop("question cap reached")
        if self.round >= self.max_rounds:
            return self._stop("round limit reached")
        self.round += 1
        if self.round == 1:
            # Round 1 may use at most half the cap, so the assessed rounds always have room.
            batch = _unique(self._first(people), asked)[:max(1, self.cap // 2)]
        else:
            batch = self._assessed(people, room)
            if batch is None:
                return self._stop("understood enough to build")
        batch = _unique(batch, asked)[:room]
        if not batch:
            return self._stop("nothing new to ask")
        return {"enough": False, "questions": batch}

    def finish(self, asked_count):
        """Called when discovery ends; records why and the last understanding."""
        if self.stopped_because is None:
            self._stop("question cap reached" if asked_count >= self.cap else "discovery ended")

    def _stop(self, reason):
        if self.stopped_because is None:
            self.stopped_because = reason
        if self.understanding is None and self.assess is not None:
            self.understanding = self._assess_now()
        return {"enough": True, "questions": []}

    # round 1
    def _first(self, people):
        """Suggested questions, then every area and tool to one person, then the extra people.

        The order matters because round 1 is trimmed to half the cap: trimming
        drops second askers, never a whole area or tool.
        """
        suggested, primary, extra = [], [], []
        for person in people:
            for question in person.get("suggested_questions") or []:
                if isinstance(question, str) and question.strip():
                    suggested.append(_item(person["id"], question.strip()))
        asks = [(area, question, _people_for(people, groups)) for area, groups, question in CORE]
        asks += [("tool:" + name, tool_question(name), _people_for(people, tool_groups(name))[:2])
                 for name in changing_tools(self.services)]
        for area, question, askers in asks:
            for index, person in enumerate(askers):
                self.area_of[(person["id"], question)] = area
                (primary if index == 0 else extra).append(_item(person["id"], question))
        return suggested + _everyone_once(people, primary, self.area_of) + primary + extra

    # later rounds
    def _assessed(self, people, room):
        """Open questions from the assessment, or None when it says enough to build."""
        answers = list(self._answers())
        understanding = self._assess_now(answers, room)
        if understanding is not None:
            self.understanding = understanding
            known = {person["id"] for person in people}
            open_questions = [
                _item(item["persona_id"], item["question"])
                for item in understanding.get("open_questions") or []
                if item.get("persona_id") in known and str(item.get("question") or "").strip()
            ][:ROUND_QUESTIONS]
            if understanding.get("enough") and not open_questions:
                return None
            # Hints and skipped rule numbers are asked too: cheap, and a model can miss them.
            return open_questions + self._hints(answers) + self._missing_rules(people, answers)
        return self._fallback(people, answers)

    def _assess_now(self, answers=None, room=None):
        if self.assess is None:
            return None
        answers = list(self._answers()) if answers is None else answers
        context = {
            "request": self.request,
            "brief": self.brief,
            "people": self.people,
            "tools": _tool_list(self.services),
            "samples": self.samples,
            "answers": answers,
            "questions_left": self.cap - len(answers) if room is None else room,
            "round": self.round,
        }
        try:
            result = self.assess(context)
        except Exception as exc:  # a failed assessment falls back; it never ends discovery early
            print("discovery assessment failed: %s" % str(exc)[:120], flush=True)
            return None
        return result if isinstance(result, dict) else None

    def _fallback(self, people, answers):
        return self._unanswered(people, answers) + self._hints(answers) + self._missing_rules(people, answers)

    def _unanswered(self, people, answers):
        asked_by_area, answered = {}, set()
        for row in answers:
            area = self.area_of.get((row["persona_id"], row["question"]))
            if area is None:
                continue
            asked_by_area.setdefault(area, set()).add(row["persona_id"])
            if not uninformative(row["answer"]):
                answered.add(area)
        batch = []
        questions = {area: question for area, _g, question in CORE}
        questions.update({"tool:" + name: tool_question(name) for name in changing_tools(self.services)})
        for area, question in questions.items():
            if area in answered or area not in asked_by_area:
                continue
            for person in [p for p in people if p["id"] not in asked_by_area[area]][:2]:
                self.area_of[(person["id"], question)] = area
                batch.append(_item(person["id"], question))
        return batch

    def _hints(self, answers):
        batch = []
        for row in answers:
            for topic in hinted_topics(row["answer"])[:HINT_LIMIT]:
                batch.append(_item(row["persona_id"], "What should the app know about %s?" % topic))
        return batch

    def _missing_rules(self, people, answers):
        heard = rule_numbers(row["answer"] for row in answers)
        if not heard:
            return []
        asked = rule_numbers(row["question"] for row in answers)
        missing = [n for n in range(1, max(heard) + 1) if n not in heard and n not in asked]
        if not missing:
            return []
        teller = _best_teller(answers)
        targets = [p for p in people if p["id"] == teller] or people[:1]
        return [_item(targets[0]["id"], "What does rule R%d say, with its numbers?" % n) for n in missing]


EVERYONE_QUESTION = (
    "What do you own in this work, and which cases, refunds, changes or approvals must go "
    "through you, and through which channel?")


def _everyone_once(people, primary, area_of):
    """One question for each person round 1 would otherwise not reach.

    Round 1 is trimmed to half the cap, which drops second askers first; a person who is
    only ever a second asker would then hear nothing, and what they own never reaches the
    build. Each such person is asked what they own and what must pass through them."""
    reached = {item["persona_id"] for item in primary}
    batch = []
    for person in people:
        persona_id = person.get("id")
        if not persona_id or persona_id in reached:
            continue
        area_of[(persona_id, EVERYONE_QUESTION)] = "ownership"
        batch.append(_item(persona_id, EVERYONE_QUESTION))
        reached.add(persona_id)
    return batch


def _people_for(people, groups):
    """The people whose group is listed; when none fits, at most two others (IT last)."""
    chosen = [person for person in people if role_group(person) in groups]
    if chosen:
        return chosen
    ordered = [p for p in people if role_group(p) != "it"] + [p for p in people if role_group(p) == "it"]
    return ordered[:FALLBACK_PEOPLE]


def _best_teller(answers):
    counts = {}
    for row in answers:
        counts[row["persona_id"]] = counts.get(row["persona_id"], 0) + len(rule_numbers([row["answer"]]))
    return max(counts, key=counts.get) if counts else None


def _item(persona_id, question):
    return {"persona_id": persona_id, "question": str(question)[:500]}


def _unique(batch, asked):
    seen = {(item["persona_id"], item["question"]) for item in asked}
    kept = []
    for item in batch:
        key = (item["persona_id"], item["question"])
        if key not in seen:
            seen.add(key)
            kept.append(item)
    return kept


# The model's side: one Pi child per assessment, in its own folder.

ASSESS_PROMPT = (
    "You are the discovery analyst for a software delivery harness. Read discovery/context.json: "
    "the client's request, the brief, the people (id, name, role), the tools the app will call, "
    "samples (real results of the read tools on the practice copy: the real field names and "
    "values), and every question asked so far with its answer. Decide whether the business is understood "
    "well enough to build the app, and write only discovery/understanding.json, as one JSON object:\n"
    '{"understood": [{"fact": "...", "source": "<person id or request>"}], '
    '"open_questions": [{"persona_id": "<id>", "question": "...", "why": "...", "default": "..."}], '
    '"enough": true or false, "reason": "..."}\n'
    "Rules for you:\n"
    "- understood: every rule, limit, amount, date rule, approval, handoff case and reply rule "
    "stated so far, with exact numbers, each with who said it. Do not invent anything.\n"
    "- open_questions: what is still missing or unclear and would change a decision the app "
    "makes: a rule named but not explained, a limit or fee without its amount, a skipped rule "
    "number, conflicting answers, a tool whose use is not explained, what to do on errors or "
    "duplicates. Never ask which field holds something a sample already shows: record it as "
    "understood with source \"samples\". Check every kind of request the request text and the brief name (for example "
    "the kinds of messages or cases they list): any that no understood fact covers is open, and "
    "its question uses the request's own words for it, not only a rule number. "
    "One topic per question, at most 300 characters, to the person whose role fits. "
    "Never repeat a question already asked to that person. At most 12, most important first, "
    "and no more than questions_left. Each open question's default is what the app does until "
    "someone answers: the most likely reading of what people already said (for example, a fee "
    "\"taken from the deposit\" means release the deposit less the fee; a field value that "
    "spells a term the rules use, such as a damage value \"minor\", means that term), with "
    "concrete values; "
    "only when nothing said points either way, the safe course: ask the customer when their "
    "information is missing, otherwise pass the ticket to a person and move no money.\n"
    "- enough: true only when every kind of request in the brief can be decided with concrete "
    "values, and no open question would change a decision. If people keep answering that they "
    "do not know, say enough and list what stays open in reason.\n"
    "Do not write any other file."
)


def parse_understanding(text):
    """The understanding object from the model's file, or None when it is not usable."""
    try:
        value = json.loads(text)
    except (TypeError, ValueError):
        match = re.search(r"\{.*\}", str(text or ""), re.DOTALL)
        if not match:
            return None
        try:
            value = json.loads(match.group(0))
        except ValueError:
            return None
    if not isinstance(value, dict):
        return None
    understood = [item for item in value.get("understood") or [] if isinstance(item, dict)]
    open_questions = [item for item in value.get("open_questions") or [] if isinstance(item, dict)]
    return {
        "understood": understood,
        "open_questions": open_questions,
        "enough": value.get("enough") is True,
        "reason": str(value.get("reason") or ""),
    }


class PiAssessor(object):
    """Runs one Pi child per assessment in folder/discovery and reads understanding.json."""

    def __init__(self, folder, environ=None, timeout=300, run_child=None):
        self.folder = Path(folder)
        self.environ = environ
        self.timeout = timeout
        self._run_child = run_child

    def __call__(self, context):
        if self._run_child is None:
            from harness.stages.adapter import run_child
            self._run_child = run_child
        work = self.folder / "discovery"
        if work.exists():
            shutil.rmtree(str(work))
        work.mkdir(parents=True)
        (work / "context.json").write_text(json.dumps(context, indent=1, default=str))
        result = self._run_child(None, "discover", str(self.folder), environ=self.environ,
                                 timeout=self.timeout, prompt=ASSESS_PROMPT)
        written = work / "understanding.json"
        if result.get("outcome") != "0" or not written.is_file():
            print("discovery assessment produced no understanding (%s)" % (result.get("error") or "no file"),
                  flush=True)
            return None
        return parse_understanding(written.read_text())
