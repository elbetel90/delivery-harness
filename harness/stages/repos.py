"""One repository per product, created as the harness identity.

GitHub App credentials select that host. Without them, a local bare
repository under repos/ is the dry run. A personal token in the product
repo's git config fails the check. No personal SSH key is read here.
"""

import subprocess
from pathlib import Path

TOKEN_MARKERS = ("ghp_", "github_pat_", "gho_")
GITHUB_APP_KEYS = (
    "GITHUB_APP_ID",
    "GITHUB_APP_PRIVATE_KEY",
    "GITHUB_APP_INSTALLATION_ID",
)


class PersonalToken(ValueError):
    """The product repo git config contains a personal token."""


class LocalRepoHost(object):
    def __init__(self, root):
        self.root = Path(root)
        self._issues = []

    def create(self, product_id):
        git_dir = self.git_dir(product_id)
        git_dir.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["git", "init", "--bare", str(git_dir)],
            check=True,
            capture_output=True,
            text=True,
        )
        return Path(git_dir).resolve().as_uri()

    def git_dir(self, product_id):
        return self.root / ("%s.git" % product_id)

    def find_open(self, title):
        for issue in self._issues:
            if issue["open"] and issue["title"] == title:
                return issue["id"]
        return None

    def open_issue(self, title, body):
        issue_id = str(len(self._issues) + 1)
        self._issues.append(
            {"id": issue_id, "title": title, "body": body, "open": True}
        )
        return issue_id


class GitHubAppHost(object):
    """Authenticated as the GitHub App. The transport performs the create call."""

    def __init__(self, environ, transport):
        self.app_id = environ["GITHUB_APP_ID"]
        self._transport = transport

    def create(self, product_id):
        if self._transport is None:
            raise ValueError("github app transport is not configured")
        return self._transport(self.app_id, product_id)


def select_host(environ, root, transport=None):
    """Use the GitHub App when its environment is set, otherwise a local repo."""
    if all(environ.get(key) for key in GITHUB_APP_KEYS):
        return GitHubAppHost(environ, transport)
    return LocalRepoHost(root)


def create_product_repo(connection, product_id, host):
    """Create the repo, refuse a personal token, and store the URL on the product."""
    repo_url = host.create(product_id)
    if hasattr(host, "git_dir"):
        check_repo(host.git_dir(product_id))
    cursor = connection.execute(
        "UPDATE products SET repo_url = ? WHERE product_id = ?",
        (repo_url, product_id),
    )
    if cursor.rowcount != 1:
        raise ValueError("product not found")
    connection.commit()
    return repo_url


def check_repo(git_dir):
    """Fail when the product repo's local git config holds a personal token."""
    completed = subprocess.run(
        ["git", "--git-dir", str(git_dir), "config", "--list", "--local"],
        capture_output=True,
        text=True,
        check=False,
    )
    text = completed.stdout or ""
    for marker in TOKEN_MARKERS:
        if marker in text:
            raise PersonalToken("personal token in git config")
