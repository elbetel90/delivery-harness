"""The generic build carries the shared Factory contract and nothing from any one client."""

import re
import tempfile
import unittest
from pathlib import Path

from harness.discovery.understanding import CORE
from harness.stages.product import GENERIC_IMPLEMENT_TASK, GENERIC_SPECS, _place_specs, build_profile

CONTRACT = Path(GENERIC_SPECS) / "CONTRACT.md"
# Names that belong to one client. None may appear in what every client's build reads.
CLIENT_WORDS = ("Halden", "Larkspur", "Ridgeline", "Brightfix", "Rosa", "Tomas", "R10", "holiday")


class ContractTest(unittest.TestCase):
    def test_the_contract_lists_every_delivery_kind_and_event(self):
        text = CONTRACT.read_text()
        for kind in ("ticket.created", "schedule.<name>", "webhook", "approval.decided", "refund.settled"):
            self.assertIn(kind, text)
        self.assertIn("factory-contract", text)  # says where it comes from

    def test_the_generic_build_reads_it_and_names_no_client(self):
        self.assertIn("CONTRACT.md", GENERIC_IMPLEMENT_TASK)
        generic = [GENERIC_IMPLEMENT_TASK, CONTRACT.read_text()]
        generic += [path.read_text() for path in Path(GENERIC_SPECS).rglob("*.py")]
        for text in generic:
            for word in CLIENT_WORDS:
                self.assertIsNone(re.search(r"\b%s\b" % word, text), word)
        self.assertNotIn("120", GENERIC_IMPLEMENT_TASK)

    def test_the_contract_is_placed_in_the_checkout(self):
        dest = Path(tempfile.mkdtemp())
        profile = {"name": "generic", "specs": str(GENERIC_SPECS), "packages": ("counter", "rules")}
        _place_specs(profile, dest)
        self.assertEqual((dest / "CONTRACT.md").read_text(), CONTRACT.read_text())

    def test_discovery_asks_about_scheduled_work(self):
        self.assertIn("scheduled_work", [topic for topic, _groups, _question in CORE])



class RoleRoutingTest(unittest.TestCase):
    def test_common_role_titles_reach_a_question_group(self):
        from harness.discovery.understanding import role_group

        for role, group in (("accounts", "finance"), ("Accounts", "finance"), ("account manager", "sales"),
                            ("customer care lead", "support"), ("kitchen operations", "ops")):
            self.assertEqual(role_group({"role": role, "display_name": "x"}), group, role)


if __name__ == "__main__":
    unittest.main()
