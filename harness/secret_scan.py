"""Fail when a file contains a private key or a token pattern.

The fixture under harness/tests/fixtures is a test input. A tree scan skips
it. Pass that file with --paths to prove the scanner rejects it.
"""

import re
import subprocess
import sys
from pathlib import Path

PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
BEARER = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/+=-]{8,}")
ACCESS_KEY = "AK" + "IA"
TEXT_SUFFIXES = {".py", ".md", ".toml", ".sql", ".yml", ".yaml", ".txt", ".json"}
SKIP_PARTS = {".git", ".venv", "__pycache__"}


def findings_in_text(text):
    found = []
    for number, line in enumerate(text.splitlines(), 1):
        if ACCESS_KEY in line:
            found.append((number, "access-key-id"))
        if BEARER.search(line):
            found.append((number, "bearer-token"))
        if PRIVATE_KEY.search(line):
            found.append((number, "private-key"))
    return found


def _skipped(path, root):
    parts = set(path.parts)
    if parts & SKIP_PARTS:
        return True
    fixture = root / "harness" / "tests" / "fixtures"
    try:
        path.resolve().relative_to(fixture.resolve())
    except ValueError:
        return False
    return True


def scan_tree(root):
    """Scan files a commit can add. Ignored local notes are not part of that set."""
    root = Path(root)
    found = []
    for path in _commit_files(root):
        found.extend(_scan_file(path))
    return found


def _commit_files(root):
    completed = subprocess.run(
        ["git", "ls-files", "-c", "-o", "--exclude-standard"],
        cwd=str(root),
        capture_output=True,
        text=True,
        check=True,
    )
    files = []
    for name in completed.stdout.splitlines():
        path = root / name
        if path.suffix not in TEXT_SUFFIXES or not path.is_file():
            continue
        if _skipped(path, root):
            continue
        files.append(path)
    return files


def scan_paths(paths):
    found = []
    for path in paths:
        found.extend(_scan_file(Path(path)))
    return found


def _scan_file(path):
    try:
        text = path.read_text()
    except (OSError, UnicodeError):
        return []
    return [(str(path), number, kind) for number, kind in findings_in_text(text)]


def main(argv):
    if "--paths" in argv:
        index = argv.index("--paths")
        found = scan_paths(argv[index + 1 :])
    else:
        found = scan_tree(Path("."))
    for path, number, kind in found:
        print("%s:%s: %s" % (path, number, kind), file=sys.stderr)
    if found:
        print("secret scan failed: %s finding(s)" % len(found), file=sys.stderr)
        return 1
    print("secret scan passed")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
