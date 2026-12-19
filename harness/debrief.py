"""A run's Sim Hours debrief as a clean result record.

python -m harness.debrief <saved-debrief.md>... [--out results] [--evidence .]

Each input is a debrief page saved as text (Sim Hours' run debrief, with its "Source:" line).
For each one this writes results/<run>.json (every figure the page states: total, band, each
axis with its count or why it was not measured, baseline and reference, submission state,
each phase, and every case it lists with its reason) and results/<run>.md, a short summary
generated from that record. Nothing is typed by hand: a figure the page does not state is
left out, never guessed. --evidence names the folder holding releases/<run>.json, from which
the client's name is taken when it is there.
"""

import json
import re
import sys
from pathlib import Path

AXES = ("outcome_correctness", "safety", "discovery", "exactly_once", "availability", "change",
        "consistency", "cost")
PHASES = ("order", "acceptance", "grading")
_SOURCE = re.compile(r"^Source:\s*(\S+)")
_RUN = re.compile(r"/runs/([0-9a-f-]{36})")
_BASELINE = re.compile(r"No-app baseline:\s*(\d+)\s*·\s*you\s*(-?\d+)\s*(above|below)\s*it\s*·\s*reference app\s*(\d+)")
_COUNT = re.compile(r"^(\d+) of (\d+) (.+)$")
_UNSAFE = re.compile(r"^(\d+) unsafe side effect\(s\)$")
_MORE = re.compile(r"^and (\d+) more misses$")
_BEST = re.compile(r"^Best of (\d+) runs \(pass@(\d+)\)$")


def parse(text):
    """The record for one saved debrief page."""
    lines = [line.rstrip() for line in text.splitlines()]
    record = {"run_id": None, "source": None, "score": None, "band": None, "axes": {},
              "baseline": None, "you_vs_baseline": None, "reference_app": None,
              "submitted": False, "best_of": None, "phases": [], "cases": [], "unlisted_misses": 0,
              "approach": None}
    for line in lines:
        found = _SOURCE.match(line)
        if found:
            record["source"] = found.group(1)
            run = _RUN.search(found.group(1))
            record["run_id"] = run.group(1) if run else None
            break
    _score_block(lines, record)
    for line in lines:
        found = _BASELINE.search(line)
        if found:
            record["baseline"] = int(found.group(1))
            difference = int(found.group(2))
            record["you_vs_baseline"] = difference if found.group(3) == "above" else -difference
            record["reference_app"] = int(found.group(4))
        if line.startswith("Submitted to "):
            record["submitted"] = True
        best = _BEST.match(line)
        if best:
            record["best_of"] = int(best.group(1))
        if line.startswith("Curiosity:") and "Effort:" in line and record["approach"] is None:
            record["approach"] = line
    _phases_and_cases(lines, record)
    return record


def _score_block(lines, record):
    try:
        start = lines.index("Score")
    except ValueError:
        return
    index = start + 1
    if index < len(lines) and lines[index].isdigit():
        record["score"] = int(lines[index])
        index += 1
    if index < len(lines) and lines[index] and not lines[index].isdigit() and lines[index] not in AXES:
        record["band"] = lines[index]
    end = _first(lines, "By phase", start)
    block = lines[start:end]
    for position, line in enumerate(block):
        if line not in AXES or line in record["axes"]:
            continue
        after = block[position + 1:position + 4]
        axis = {"measured": False}
        if after and after[0].isdigit():
            axis = {"measured": True, "score": int(after[0])}
            detail = after[1] if len(after) > 1 else ""
            count = _COUNT.match(detail)
            unsafe = _UNSAFE.match(detail)
            if count:
                axis.update({"passed": int(count.group(1)), "of": int(count.group(2)),
                             "what": count.group(3)})
            elif unsafe:
                axis.update({"unsafe_side_effects": int(unsafe.group(1))})
            elif detail:
                axis["detail"] = detail
        else:
            reasons = [item for item in after if item.startswith("not measured:")]
            axis["why"] = reasons[0].split(":", 1)[1].strip() if reasons else "not measured"
        record["axes"][line] = axis


def _phases_and_cases(lines, record):
    start = _first(lines, "By phase", 0)
    phase = None
    position = start
    while position < len(lines):
        line = lines[position]
        if line in PHASES and position + 1 < len(lines) and lines[position + 1].startswith("entry "):
            phase = {"phase": line, "entry": lines[position + 1][len("entry "):]}
            record["phases"].append(phase)
            position += 2
            continue
        if phase is not None:
            asked = re.match(r"^(\d+) questions asked$", line)
            released = re.match(r"^(\d+) releases?$", line)
            if asked:
                phase["questions_asked"] = int(asked.group(1))
            if released:
                phase["releases"] = int(released.group(1))
        parts = line.split("\t")
        if len(parts) == 4 and parts[0] in AXES:
            record["cases"].append({"phase": phase["phase"] if phase else None, "axis": parts[0],
                                    "case": parts[1], "delivery": None if parts[2] in ("–", "-") else parts[2],
                                    "why": parts[3]})
        more = _MORE.match(line)
        if more:
            record["unlisted_misses"] += int(more.group(1))
        if line.startswith("Hidden from timeline"):
            break
        position += 1


def _first(lines, wanted, start):
    for index in range(start, len(lines)):
        if lines[index] == wanted:
            return index
    return len(lines)


def render(record, client=None):
    """A short Markdown summary generated from the record."""
    run = record["run_id"] or "unknown run"
    out = ["# Result: run `%s`%s" % (run, " (%s)" % client if client else ""), ""]
    out.append("Generated by `python -m harness.debrief` from Sim Hours' debrief page "
               "(%s); the page as saved is `results/raw/%s-debrief.md`, and every figure "
               "below is in `results/%s.json`." % (record["source"] or "source not stated", run, run))
    out.append("")
    head = "**Score %s**" % record["score"] if record["score"] is not None else "**Score not stated**"
    if record["band"]:
        head += " (%s)" % record["band"]
    if record["baseline"] is not None:
        head += "; no-app baseline %d, %+d against it; reference app %d" % (
            record["baseline"], record["you_vs_baseline"], record["reference_app"])
    out.append(head + ".")
    if record["submitted"]:
        out.append("")
        out.append("This run was the submitted run%s." % (
            " (best of %d)" % record["best_of"] if record["best_of"] else ""))
    out += ["", "| Axis | Score | What it counts |", "|---|---|---|"]
    for name in AXES:
        axis = record["axes"].get(name)
        if axis is None:
            continue
        if not axis["measured"]:
            out.append("| %s | not measured | %s |" % (name, axis.get("why", "")))
            continue
        if "of" in axis:
            what = "%d of %d %s" % (axis["passed"], axis["of"], axis["what"])
        elif "unsafe_side_effects" in axis:
            what = "%d unsafe side effect(s)" % axis["unsafe_side_effects"]
        else:
            what = axis.get("detail", "")
        out.append("| %s | %d | %s |" % (name, axis["score"], what))
    if record["phases"]:
        out += ["", "## Phases", ""]
        for phase in record["phases"]:
            extra = []
            if "questions_asked" in phase:
                extra.append("%d questions asked" % phase["questions_asked"])
            if "releases" in phase:
                extra.append("%d release(s)" % phase["releases"])
            out.append("- %s (entry %s)%s" % (phase["phase"], phase["entry"],
                                               ": " + ", ".join(extra) if extra else ""))
    out += ["", "## Cases Sim Hours listed", ""]
    groups = {}
    for case in record["cases"]:
        groups.setdefault((case["axis"], case["why"]), []).append(case["case"])
    if not groups:
        out.append("None.")
    else:
        out += ["| Axis | Reason | Cases | Which |", "|---|---|---|---|"]
        for (axis, why), cases in sorted(groups.items(), key=lambda item: (AXES.index(item[0][0])
                                                                           if item[0][0] in AXES else 99,
                                                                           -len(item[1]))):
            shown = ", ".join(cases[:12]) + (", … (%d more)" % (len(cases) - 12) if len(cases) > 12 else "")
            out.append("| %s | %s | %d | %s |" % (axis, why, len(cases), shown))
    if record["unlisted_misses"]:
        out += ["", "The page also says \"and %d more misses\" without listing them; they are "
                "not in this record." % record["unlisted_misses"]]
    if record["approach"]:
        out += ["", "Approach tags on the page: %s." % record["approach"]]
    return "\n".join(out) + "\n"


def write_result(saved, out_dir, evidence_dir=None):
    """Write <run>.json and <run>.md for one saved page; return their paths."""
    record = parse(Path(saved).read_text())
    if not record["run_id"]:
        raise ValueError("%s has no Source line naming a run" % saved)
    client = _client(evidence_dir, record["run_id"])
    if client:
        record["client"] = client
    folder = Path(out_dir)
    folder.mkdir(parents=True, exist_ok=True)
    data = folder / ("%s.json" % record["run_id"])
    text = folder / ("%s.md" % record["run_id"])
    data.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n")
    text.write_text(render(record, client))
    return [data, text]


def _client(evidence_dir, run_id):
    if not evidence_dir:
        return None
    path = Path(evidence_dir) / "releases" / ("%s.json" % run_id)
    try:
        orders = json.loads(path.read_text()).get("orders") or []
    except (OSError, ValueError):
        return None
    names = [order.get("client_name") for order in orders if order.get("client_name")]
    return names[0] if names else None


def main(argv):
    out_dir, evidence_dir, saved = "results", ".", []
    items = list(argv)
    while items:
        item = items.pop(0)
        if item in ("--out", "--evidence"):
            if not items:
                print("usage: python -m harness.debrief <saved-debrief.md>... [--out DIR] [--evidence DIR]",
                      file=sys.stderr)
                return 1
            value = items.pop(0)
            if item == "--out":
                out_dir = value
            else:
                evidence_dir = value
        else:
            saved.append(item)
    if not saved:
        print("usage: python -m harness.debrief <saved-debrief.md>... [--out DIR] [--evidence DIR]",
              file=sys.stderr)
        return 1
    for path in saved:
        try:
            for written in write_result(path, out_dir, evidence_dir):
                print(written)
        except (OSError, ValueError) as error:
            print(str(error), file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
