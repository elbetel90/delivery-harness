"""One repository per product, created as the harness identity.

GitHub App credentials select that host. Without them, a local bare
repository under repos/ is the dry run. A personal token in the product
repo's git config fails the check. No personal SSH key is read here.
"""

import base64
import json
import subprocess
from pathlib import Path

from harness.stages.github_app import github_request, sign_app_jwt

TOKEN_MARKERS = ("ghp_", "github_pat_", "gho_")
GITHUB_APP_KEYS = (
    "GITHUB_APP_ID",
    "GITHUB_APP_PRIVATE_KEY",
    "GITHUB_APP_INSTALLATION_ID",
)


LOCAL_IDENTITY = ("delivery-harness", "harness@localhost")


class PersonalToken(ValueError):
    """The product repo git config contains a personal token."""


class LocalRepoHost(object):
    def __init__(self, root):
        self.root = Path(root)
        self._issues = []
        self._load()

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

    def commit_identity(self):
        """Name and email the harness commits under in a local repo."""
        return LOCAL_IDENTITY

    def working_copy(self, product_id, dest, repo_url=None):
        """Clone the bare repo. An existing work tree is reused."""
        del repo_url
        dest = Path(dest)
        if (dest / ".git").is_dir():
            return dest
        if dest.exists():
            raise ValueError("checkout path is not a git work tree")
        dest.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["git", "clone", str(self.git_dir(product_id)), str(dest)],
            check=True,
            capture_output=True,
            text=True,
        )
        return dest

    def find_open(self, title):
        self._load()
        for issue in self._issues:
            if issue["open"] and issue["title"] == title:
                return issue["id"]
        return None

    def open_issue(self, title, body):
        self._load()
        issue_id = str(len(self._issues) + 1)
        self._issues.append(
            {"id": issue_id, "title": title, "body": body, "open": True}
        )
        self._save()
        return issue_id

    def _path(self):
        return self.root / "issues.json"

    def _load(self):
        path = self._path()
        if not path.is_file():
            self._issues = []
            return
        self._issues = json.loads(path.read_text())

    def _save(self):
        self.root.mkdir(parents=True, exist_ok=True)
        self._path().write_text(json.dumps(self._issues))


class GitHubAppHost(object):
    """Authenticated as the GitHub App. The installation token is not stored in git config."""

    def __init__(self, environ, transport=None):
        self.app_id = environ["GITHUB_APP_ID"]
        self._installation = environ["GITHUB_APP_INSTALLATION_ID"]
        self._private_key = environ["GITHUB_APP_PRIVATE_KEY"]
        self._org = environ.get("GITHUB_APP_ORG") or ""
        # Public so the grader can read the product; PRODUCT_REPO_PRIVATE=1 keeps it private.
        self._private = environ.get("PRODUCT_REPO_PRIVATE") == "1"
        self._request = github_request if transport is None else transport
        self._token = None
        self._repos = {}
        self._identity = None
        self._bot_name = environ.get("GITHUB_APP_BOT_NAME") or ""
        self._bot_email = environ.get("GITHUB_APP_BOT_EMAIL") or ""

    def create(self, product_id):
        document = self._call(
            "POST",
            _repo_collection(self._org),
            {"name": product_id, "private": self._private},
        )
        url = document.get("clone_url") or ""
        full = document.get("full_name") or ""
        if not url or not full:
            raise ValueError("github app create failed")
        self._repos[product_id] = full
        return url

    def bind(self, product_id, repo_url):
        self._repos[product_id] = full_name(repo_url)

    def commit_identity(self):
        """The App's bot account, so GitHub shows the App, not a person, on each commit.

        GITHUB_APP_BOT_NAME and GITHUB_APP_BOT_EMAIL skip the lookup.
        """
        if self._identity is not None:
            return self._identity
        if self._bot_name and self._bot_email:
            self._identity = (self._bot_name, self._bot_email)
            return self._identity
        app = self._call("GET", "https://api.github.com/app", None, sign_app_jwt(self.app_id, self._private_key))
        login = "%s[bot]" % app["slug"]
        user = self._call("GET", "https://api.github.com/users/%s" % login.replace("[", "%5B").replace("]", "%5D"), None)
        self._identity = (login, "%s+%s@users.noreply.github.com" % (user["id"], login))
        return self._identity

    def find_open(self, title):
        full = self._full(title)
        issues = self._call("GET", _issues_url(full, listing=True), None)
        if not isinstance(issues, list):
            raise ValueError("github app issue list failed")
        for issue in issues:
            if issue.get("title") == title and issue.get("state", "open") == "open":
                return str(issue["number"])
        return None

    def open_issue(self, title, body):
        full = self._full(title)
        issue = self._call(
            "POST",
            _issues_url(full, listing=False),
            {"title": title, "body": body},
        )
        number = issue.get("number")
        if not number:
            raise ValueError("github app open issue failed")
        return str(number)

    def working_copy(self, product_id, dest, repo_url=None):
        url = repo_url or ""
        if not url:
            raise ValueError("repo url is missing")
        dest = Path(dest)
        if (dest / ".git").is_dir():
            return dest
        if dest.exists():
            raise ValueError("checkout path is not a git work tree")
        dest.parent.mkdir(parents=True, exist_ok=True)
        header = _extraheader(self._ensure_token())
        completed = subprocess.run(
            ["git", "-c", header, "clone", url, str(dest)],
            capture_output=True,
            text=True,
            check=False,
        )
        if completed.returncode != 0:
            raise ValueError("git clone failed")
        return dest

    def push(self, repo, refspec, run=None):
        header = _extraheader(self._ensure_token())
        argv = [
            "git",
            "-C",
            str(repo),
            "-c",
            "credential.helper=",
            "-c",
            header,
            "push",
            "origin",
            refspec,
        ]
        runner = subprocess.run if run is None else run
        completed = runner(argv, capture_output=True, text=True, check=False)
        if completed.returncode != 0:
            raise ValueError("git push failed")
        return argv

    def _full(self, title):
        product_id = title.split(" ", 1)[0]
        full = self._repos.get(product_id)
        if not full:
            raise ValueError("product repo is unknown")
        return full

    def _ensure_token(self):
        if self._token:
            return self._token
        signed = sign_app_jwt(self.app_id, self._private_key)
        url = (
            "https://api.github.com/app/installations/%s/access_tokens"
            % self._installation
        )
        document = self._call("POST", url, None, signed)
        token = document.get("token") or ""
        if not token:
            raise ValueError("github app installation token failed")
        self._token = token
        return token

    def _call(self, method, url, payload, signed=None):
        if signed is None:
            signed = sign_app_jwt(self.app_id, self._private_key)
            # Installation calls use the installation token, not the app JWT.
            if "/access_tokens" not in url:
                signed = self._ensure_token()
        headers = _headers(signed)
        body = b""
        if payload is not None and method != "GET":
            body = json.dumps(payload).encode("utf-8")
        status, document = self._request(method, url, headers, body)
        if status < 200 or status >= 300:
            reason = document.get("message") if isinstance(document, dict) else ""
            raise ValueError("github app request failed: %s %s %s" % (
                method, url.split("?")[0].replace("https://api.github.com", ""), status) + (
                " (%s)" % reason if reason else ""))
        return document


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


def full_name(url):
    """owner/repo from an https clone URL."""
    text = url[:-4] if url.endswith(".git") else url
    parts = [part for part in text.rstrip("/").split("/") if part]
    if len(parts) < 2:
        raise ValueError("repo url has no owner")
    return "%s/%s" % (parts[-2], parts[-1])


def _repo_collection(org):
    if org:
        return "https://api.github.com/orgs/%s/repos" % org
    return "https://api.github.com/user/repos"


def _issues_url(full, listing):
    base = "https://api.github.com/repos/%s/issues" % full
    if listing:
        return base + "?state=open&per_page=100"
    return base


def _headers(credential):
    scheme = "Bearer"
    return {
        "Authorization": scheme + " " + credential,
        "Accept": "application/vnd.github+json",
        "User-Agent": "delivery-harness",
    }


def _extraheader(token):
    """GitHub's git server accepts the installation token as the basic password."""
    raw = b"x-access-token:" + token.encode("utf-8")
    encoded = base64.b64encode(raw).decode("ascii")
    return "http.extraheader=AUTHORIZATION: Basic " + encoded
