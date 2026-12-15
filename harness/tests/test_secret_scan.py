import subprocess
import sys
import unittest
from pathlib import Path

from harness.secret_scan import findings_in_text, scan_paths, scan_tree

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "banned_token.txt"


class SecretScanTest(unittest.TestCase):
    def test_fixture_fails_the_scan(self):
        found = scan_paths([str(FIXTURE)])
        kinds = [kind for _path, _number, kind in found]
        self.assertIn("access-key-id", kinds)
        self.assertIn("bearer-token", kinds)
        completed = subprocess.run(
            [sys.executable, "-m", "harness.secret_scan", "--paths", str(FIXTURE)],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
        )
        self.assertEqual(completed.returncode, 1)

    def test_tree_scan_ignores_the_fixture(self):
        self.assertEqual(scan_tree(ROOT), [])

    def test_private_key_pattern_fails(self):
        sample = "-----BEGIN " + "PRIVATE KEY-----\nabc\n"
        kinds = [kind for _number, kind in findings_in_text(sample)]
        self.assertIn("private-key", kinds)

    def test_clean_text_passes(self):
        self.assertEqual(findings_in_text("listen address is configured\n"), [])


if __name__ == "__main__":
    unittest.main()
