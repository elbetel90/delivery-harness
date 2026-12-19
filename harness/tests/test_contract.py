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

    def test_the_contract_says_how_to_serve_and_where_files_go(self):
        text = CONTRACT.read_text()
        for words in ("at the same time", "own thread", "lock per ticket", "half the deadline",
                      "APP_STATE_DIR", "Log every world call", "sent_wall_ms"):
            self.assertIn(words, text)

    def test_the_build_looks_values_up_before_handing_off(self):
        task = GENERIC_IMPLEMENT_TASK
        self.assertIn("look for it while the ticket is handled", task)
        self.assertIn("never from the customer's text", task)
        self.assertIn("APP_STATE_DIR", task)
        self.assertNotIn("dollars", task)  # the client's currency, whatever it is

    def test_discovery_asks_about_scheduled_work(self):
        self.assertIn("scheduled_work", [topic for topic, _groups, _question in CORE])



class RoleRoutingTest(unittest.TestCase):
    def test_common_role_titles_reach_a_question_group(self):
        from harness.discovery.understanding import role_group

        for role, group in (("accounts", "finance"), ("Accounts", "finance"), ("account manager", "sales"),
                            ("customer care lead", "support"), ("kitchen operations", "ops")):
            self.assertEqual(role_group({"role": role, "display_name": "x"}), group, role)


class RuntimeStateTest(unittest.TestCase):
    def test_database_files_are_runtime_state(self):
        from harness.stages.product import is_runtime_state

        for name in (".counter-state.sqlite", "state.sqlite-wal", "x.sqlite-shm", "app.db", "a.db-journal",
                     "s.sqlite3"):
            self.assertTrue(is_runtime_state(name), name)
        for name in ("store.py", "mold.json", "database.md", "sqlite_notes.txt"):
            self.assertFalse(is_runtime_state(name), name)

    def test_a_product_commit_leaves_databases_out_and_untracks_an_old_one(self):
        import subprocess

        from harness.stages.product import _add

        repo = Path(tempfile.mkdtemp())
        git = ["git", "-C", str(repo)]
        subprocess.run(git + ["init", "-q"], check=True)
        (repo / "app.py").write_text("x = 1\n")
        (repo / ".counter-state.sqlite").write_text("old")
        subprocess.run(git + ["add", "--", "app.py", ".counter-state.sqlite"], check=True)
        (repo / "state.sqlite-wal").write_text("new")
        _add(repo)
        staged = subprocess.run(git + ["diff", "--cached", "--name-status"], check=True,
                                capture_output=True, text=True).stdout.split()
        self.assertIn("app.py", staged)
        self.assertNotIn(".counter-state.sqlite", staged)
        self.assertNotIn("state.sqlite-wal", staged)
        self.assertTrue((repo / ".counter-state.sqlite").exists())


class BriefTest(unittest.TestCase):
    def test_the_brief_is_read_from_the_real_view_and_the_mock(self):
        from harness.discovery.worker import _brief

        real = {"ok": True, "data": {"scenario": {"id": "s", "title": "T", "instruction_md": "Build a desk."}}}
        self.assertEqual(_brief(real), "Build a desk.")
        self.assertEqual(_brief({"data": {"scenario": {"brief": "mock"}}}), "mock")
        self.assertEqual(_brief({"data": {"scenario": {"title": "T"}}}), "")


if __name__ == "__main__":
    unittest.main()
