"""A new client is built from the generic plumbing tests; Halden keeps its own."""

import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from harness.stages.product import (
    GENERIC_SPECS,
    REPO,
    _place_specs,
    _write_layout,
    build_profile,
    discovery_record,
    example_modules,
)

# final_sale is not here on purpose: it is in the harness's own health probe, sent to every app.
HALDEN_WORDS = re.compile(r"helpdesk_|payments_|teamchat_|HO-\d|TK-\d|SHIP|returns\.")


def _mold(folder, rules):
    (Path(folder) / "mold.json").write_text(json.dumps({"rules": rules, "services": {"tools": []}}))


class ProfileTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(str(self.folder), ignore_errors=True)

    def test_a_client_with_an_understanding_gets_the_generic_profile(self):
        _mold(self.folder, {"text": "rent bikes", "discovery": {"understanding": None}})
        profile = build_profile(self.folder)
        self.assertEqual(profile["name"], "generic")
        self.assertEqual(profile["packages"], ("counter", "rules"))

    def test_the_record_is_found_as_stored_and_inside_a_change_mold(self):
        record = {"understanding": {"understood": []}}
        stored = {"text": json.dumps({"text": "rent bikes", "discovery": record}), "raw_answers": []}
        change = {"previous_version": "1", "text": json.dumps(stored), "change": "peak season"}
        for rules in (stored, change, json.dumps(change)):
            self.assertEqual(discovery_record(rules), record)
        self.assertIsNone(discovery_record({"text": json.dumps({"text": "returns desk"})}))
        _mold(self.folder, change)
        self.assertEqual(build_profile(self.folder)["name"], "generic")

    def test_halden_and_a_missing_mold_keep_the_halden_profile(self):
        self.assertEqual(build_profile(self.folder)["name"], "halden")
        _mold(self.folder, {"text": "returns desk"})
        profile = build_profile(self.folder, app_root=REPO)
        self.assertEqual((profile["name"], profile["packages"]), ("halden", ("counter", "returns")))

    def test_generic_specs_land_in_counter_and_an_empty_rules_package(self):
        _mold(self.folder, {"text": "x", "discovery": {}})
        profile = build_profile(self.folder)
        _place_specs(profile, self.folder)
        _write_layout(self.folder, profile)
        self.assertTrue((self.folder / "counter" / "tests" / "test_results.py").is_file())
        self.assertTrue((self.folder / "rules" / "tests" / "__init__.py").is_file())
        self.assertFalse((self.folder / "returns").exists())
        self.assertIn("rules:", (self.folder / "layout.txt").read_text())
        self.assertIn("counter.tests.test_process", example_modules(self.folder))


class GenericSpecsTest(unittest.TestCase):
    def test_the_generic_tests_name_no_halden_tool_or_rule(self):
        for path in sorted(GENERIC_SPECS.rglob("*.py")):
            found = HALDEN_WORDS.findall(path.read_text())
            self.assertEqual(found, [], str(path))

    def test_the_reference_app_passes_the_generic_tests(self):
        """Proof the generic tests ask only for plumbing any correct app has."""
        folder = Path(tempfile.mkdtemp())
        try:
            shutil.copytree(str(REPO / "counter"), str(folder / "counter"),
                            ignore=shutil.ignore_patterns("tests", "__pycache__"))
            shutil.copytree(str(REPO / "returns"), str(folder / "returns"),
                            ignore=shutil.ignore_patterns("tests", "__pycache__"))
            shutil.copytree(str(GENERIC_SPECS / "counter" / "tests"), str(folder / "counter" / "tests"))
            modules = ["counter.tests." + path.stem
                       for path in sorted((folder / "counter" / "tests").glob("test_*.py"))]
            completed = subprocess.run(
                [sys.executable, "-m", "unittest"] + modules,
                cwd=str(folder), env={"PATH": "/usr/bin:/bin", "PYTHONPATH": str(folder),
                                      "PYTHONDONTWRITEBYTECODE": "1"},
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
            self.assertEqual(completed.returncode, 0, completed.stderr.decode()[-2000:])
        finally:
            shutil.rmtree(str(folder), ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
