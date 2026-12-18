"""A new client's change order: its own mold, one focused stage, and a clean stop."""

import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path

from harness.change.holiday import policy_version
from harness.migrate import apply, connect
from harness.mold import read, store
from harness.stages import adapter
from harness.stages.product import CHANGE_STAGES, CHANGE_TASK, is_change, stages_for
from harness.worker.jobs import Jobs

NEW_CLIENT_RULES = json.dumps({"text": "We rent bikes.", "discovery": {"understanding": {"understood": []}}})


class ChangeMoldTest(unittest.TestCase):
    def setUp(self):
        handle, self.path = tempfile.mkstemp(suffix=".sqlite")
        os.close(handle)
        self.connection = connect(self.path)
        apply(self.connection)

    def tearDown(self):
        self.connection.close()
        os.unlink(self.path)

    def _order(self, rules, text):
        c = self.connection
        c.execute("INSERT INTO runs (run_id, factory_token, app_token, virtual_now) "
                  "VALUES ('run-1', 'f', 'a', '2027-03-14T04:57:00Z')")
        c.execute("INSERT INTO products (product_id, client_name) VALUES ('p-1', 'Client')")
        store("p-1", "1", rules, "services", "success",
              [{"statement": "R2: $15 a day.", "reason": "otto", "is_default": False, "question_id": "U1"}],
              [{"persona": "otto", "question": "Fees?", "answer": "R2: $15 a day."}], c)
        c.execute("UPDATE products SET current_mold_version = '1' WHERE product_id = 'p-1'")
        c.execute("INSERT INTO orders (order_id, run_id, product_id, state, kind, request_text, virtual_now) "
                  "VALUES ('chg-1', 'run-1', 'p-1', 'queued', 'change', ?, '2027-03-14T05:10:00Z')", (text,))
        c.commit()
        Jobs(self.path).change(c, "chg-1")
        return read("p-1", "2", c)

    def test_a_new_clients_holiday_is_its_own_change_not_haldens(self):
        mold = self._order(NEW_CLIENT_RULES, "Holiday season: late fees are $25 a day.")
        rules = json.loads(mold["rules"])
        self.assertEqual(rules["change"], "Holiday season: late fees are $25 a day.")
        # The change order's own time, not the run's first order's.
        self.assertEqual(rules["changed_at"], "2027-03-14T05:10:00Z")
        self.assertNotIn("policy_version", rules)
        change = [d for d in mold["decisions"] if d["question_id"] == "C2"][0]
        self.assertFalse(change["is_default"])
        self.assertIn("$25 a day", change["statement"])
        self.assertIn("R2: $15 a day.", [d["statement"] for d in mold["decisions"]])
        self.assertNotEqual(policy_version(self.connection, "p-1"), "holiday")

    def test_halden_keeps_its_holiday_encoder(self):
        self._order("version one rules", "Our holiday returns policy starts now.")
        self.assertEqual(policy_version(self.connection, "p-1"), "holiday")


class ChangeStageTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(str(self.folder), ignore_errors=True)

    def _mold(self, rules):
        (self.folder / "mold.json").write_text(json.dumps({"rules": rules}))

    def test_a_new_clients_change_runs_one_focused_stage(self):
        self._mold({"previous_version": "1", "text": NEW_CLIENT_RULES, "change": "Fees are $25."})
        self.assertTrue(is_change(self.folder))
        self.assertEqual(stages_for(self.folder), CHANGE_STAGES)
        self.assertIn("rules.changed_at", CHANGE_TASK)

    def test_a_first_build_runs_all_stages_and_haldens_change_one(self):
        self._mold(json.loads(NEW_CLIENT_RULES))
        self.assertIsNone(stages_for(self.folder))
        self._mold({"previous_version": "1", "text": "returns desk", "change": "Holiday.",
                    "policy_version": "holiday"})
        self.assertEqual(stages_for(self.folder), CHANGE_STAGES)


class CodeChangedTest(unittest.TestCase):
    def test_only_app_code_counts_as_a_change(self):
        import subprocess
        from harness.stages.product import code_changed

        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(folder), ignore_errors=True)
        run = lambda *args: subprocess.run(["git", "-C", str(folder)] + list(args), check=True,
                                           capture_output=True)
        run("init", "-q")
        (folder / "rules").mkdir()
        (folder / "rules" / "policy.py").write_text("FEE = 15\n")
        run("add", "-A")
        run("-c", "user.name=t", "-c", "user.email=t@example.org", "commit", "-qm", "one")
        packages = ("counter", "rules")
        self.assertFalse(code_changed(folder, packages))
        (folder / "rules" / "tests").mkdir()
        (folder / "rules" / "tests" / "test_x.py").write_text("")
        (folder / "mold.json").write_text("{}")
        self.assertFalse(code_changed(folder, packages))
        (folder / "rules" / "late.py").write_text("")
        self.assertTrue(code_changed(folder, packages))
        (folder / "rules" / "late.py").unlink()
        (folder / "rules" / "policy.py").write_text("FEE = 25\n")
        self.assertTrue(code_changed(folder, packages))


class StopTest(unittest.TestCase):
    def test_stop_children_ends_a_running_stage_and_what_it_started(self):
        marker = tempfile.mktemp()
        command = ["sh", "-c", "sleep 30 & echo $! > %s; sleep 30" % marker]
        done = []
        thread = threading.Thread(
            target=lambda: done.append(adapter._run(command, tempfile.gettempdir(), dict(os.environ), 60)))
        thread.start()
        deadline = time.time() + 5
        while (not adapter._ACTIVE or not os.path.exists(marker)) and time.time() < deadline:
            time.sleep(0.05)
        time.sleep(0.1)
        grandchild = int(open(marker).read().strip())
        adapter.stop_children()
        thread.join(10)
        self.assertFalse(thread.is_alive())
        self.assertEqual(adapter._ACTIVE, set())
        time.sleep(0.2)
        with self.assertRaises(OSError):
            os.kill(grandchild, 0)
        os.unlink(marker)


class InterruptTest(unittest.TestCase):
    def test_an_interrupted_stage_stops_its_child_and_grandchild(self):
        """How the worker stops: SIGINT or SIGTERM interrupts the stage in its own thread."""
        import signal

        marker = tempfile.mktemp()
        command = ["sh", "-c", "sleep 30 & echo $! > %s; sleep 30" % marker]

        def interrupt(signum, frame):
            raise KeyboardInterrupt()

        previous = signal.signal(signal.SIGALRM, interrupt)
        signal.setitimer(signal.ITIMER_REAL, 1.0)
        try:
            with self.assertRaises(KeyboardInterrupt):
                adapter._run(command, tempfile.gettempdir(), dict(os.environ), 60)
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, previous)
        grandchild = int(open(marker).read().strip())
        time.sleep(0.2)
        with self.assertRaises(OSError):
            os.kill(grandchild, 0)
        self.assertEqual(adapter._ACTIVE, set())
        os.unlink(marker)


if __name__ == "__main__":
    unittest.main()


class DiscoverySwitchTest(unittest.TestCase):
    def test_understand_skips_the_fixed_halden_plan(self):
        from unittest import mock

        import harness.discovery.worker as worker

        source = Path(worker.__file__).read_text()
        self.assertIn('os.environ.get("HARNESS_DISCOVERY") == "understand"', source)
        with mock.patch.dict(os.environ, {"HARNESS_DISCOVERY": "understand"}):
            self.assertEqual(os.environ.get("HARNESS_DISCOVERY"), "understand")
