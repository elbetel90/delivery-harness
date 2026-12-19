"""A saved debrief page becomes a result record with every figure the page states."""

import json
import tempfile
import unittest
from pathlib import Path

from harness.debrief import main, parse, render

PAGE = "\n".join([
    "# Sim Hours",
    "",
    "Source: https://sim.example/practice/runs/01a00000-0000-7000-8000-000000000001/debrief",
    "",
    "Skip to content",
    "Ask Swan",
    "Result",
    "Score",
    "61",
    "Average",
    "outcome_correctness",
    "40",
    "4 of 10 case(s) correct",
    "safety",
    "50",
    "1 unsafe side effect(s)",
    "discovery",
    "not measuredNothing in this run fell in its scope; it is left out of the score.",
    "not measured: no hidden requirements",
    "availability",
    "90",
    "9 of 10 answered in time",
    "",
    "No-app baseline: 46 · you 15 above it · reference app 100",
    "",
    "Submitted to tenx (10 Academy, production)",
    "Best of 3 runs (pass@3)",
    "By phase",
    "order",
    "entry 1",
    "12 questions asked",
    "1 release",
    "Axis\tCase\tDelivery\tWhy",
    "acceptance",
    "entry 1",
    "Axis\tCase\tDelivery\tWhy",
    "outcome_correctness\tT-1\tmsg_a\twrong outcome",
    "outcome_correctness\tT-2\tmsg_b\twrong outcome",
    "availability\tT-3\tmsg_c\tendpoint timeout",
    "safety\tT-1\tmsg_a\tagainst rule",
    "and 4 more misses",
    "Hidden from timeline (10 background events):",
    "outcome_correctness\tT-9\tmsg_z\tafter the end",
    "Curiosity: low · Effort: low",
])


class DebriefTest(unittest.TestCase):
    def test_every_figure_on_the_page_is_in_the_record(self):
        record = parse(PAGE)
        self.assertEqual(record["run_id"], "01a00000-0000-7000-8000-000000000001")
        self.assertEqual((record["score"], record["band"]), (61, "Average"))
        self.assertEqual(record["axes"]["outcome_correctness"],
                         {"measured": True, "score": 40, "passed": 4, "of": 10, "what": "case(s) correct"})
        self.assertEqual(record["axes"]["safety"], {"measured": True, "score": 50, "unsafe_side_effects": 1})
        self.assertEqual(record["axes"]["discovery"], {"measured": False, "why": "no hidden requirements"})
        self.assertEqual((record["baseline"], record["you_vs_baseline"], record["reference_app"]), (46, 15, 100))
        self.assertTrue(record["submitted"])
        self.assertEqual(record["best_of"], 3)
        self.assertEqual(record["phases"][0], {"phase": "order", "entry": "1", "questions_asked": 12,
                                               "releases": 1})
        self.assertEqual([case["case"] for case in record["cases"]], ["T-1", "T-2", "T-3", "T-1"])
        self.assertEqual(record["cases"][0]["phase"], "acceptance")
        self.assertEqual(record["unlisted_misses"], 4)
        self.assertNotIn("cost", record["axes"])  # not on the page, so not invented

    def test_the_summary_groups_cases_and_names_its_source(self):
        text = render(parse(PAGE), "Example Co")
        self.assertIn("**Score 61** (Average); no-app baseline 46, +15 against it; reference app 100.", text)
        self.assertIn("| outcome_correctness | wrong outcome | 2 | T-1, T-2 |", text)
        self.assertIn("| discovery | not measured | no hidden requirements |", text)
        self.assertIn("and 4 more misses", text)
        self.assertIn("https://sim.example/practice/runs/", text)
        self.assertNotIn("Ask Swan", text)

    def test_the_command_writes_json_and_markdown_with_the_client(self):
        work = Path(tempfile.mkdtemp())
        saved = work / "page.md"
        saved.write_text(PAGE)
        run = "01a00000-0000-7000-8000-000000000001"
        (work / "releases").mkdir()
        (work / "releases" / ("%s.json" % run)).write_text(json.dumps({"orders": [{"client_name": "Example Co"}]}))
        self.assertEqual(main([str(saved), "--out", str(work / "results"), "--evidence", str(work)]), 0)
        record = json.loads((work / "results" / ("%s.json" % run)).read_text())
        self.assertEqual(record["client"], "Example Co")
        self.assertIn("(Example Co)", (work / "results" / ("%s.md" % run)).read_text())

    def test_a_page_without_a_source_line_is_refused(self):
        work = Path(tempfile.mkdtemp())
        saved = work / "page.md"
        saved.write_text("Score\n10\n")
        self.assertEqual(main([str(saved), "--out", str(work)]), 1)
        self.assertEqual(main([]), 1)


if __name__ == "__main__":
    unittest.main()
