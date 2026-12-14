import unittest
from pathlib import Path

from harness.layout_check import dependency_violations, scan_tree, source_violations

HARNESS = Path(__file__).resolve().parents[1]


class LayoutCheckTest(unittest.TestCase):
    def test_tree_imports_neither_checkout_nor_halden_policy(self):
        self.assertEqual(scan_tree(HARNESS), [])

    def test_dependency_list_has_no_generated_app(self):
        text = (HARNESS / "pyproject.toml").read_text()
        self.assertEqual(dependency_violations(text), [])

    def test_halden_import_fails(self):
        source = "import " + "halden.policy\n"
        self.assertIn("Halden policy module", source_violations(source)[0])

    def test_product_checkout_import_fails(self):
        source = "from " + "products.p1.abc import app\n"
        self.assertIn("product checkout", source_violations(source)[0])

    def test_import_module_of_halden_policy_fails(self):
        source = "import importlib\nimportlib.import_module(%r)\n" % "halden.policy"
        self.assertTrue(source_violations(source))

    def test_generated_app_dependency_fails(self):
        text = '[project]\ndependencies = ["halden-trail"]\n'
        self.assertTrue(dependency_violations(text))

    def test_stdlib_import_passes(self):
        self.assertEqual(source_violations("import json\n"), [])


if __name__ == "__main__":
    unittest.main()
