"""Commit wrapper. The message must name the issue and the run.

The wrapper does not pass --no-verify.
"""

import subprocess

TRAILERS = ("Issue:", "Run:")


class CommitRejected(ValueError):
    """The commit was not created."""


def commit_argv(repo, message):
    """The git argv. It never includes --no-verify."""
    return ["git", "-C", str(repo), "commit", "-m", message]


def commit_message(repo, message):
    """Create the commit, or refuse before git runs when a trailer is missing."""
    for name in TRAILERS:
        if not _trailer(message, name):
            raise CommitRejected("commit message needs %s" % name)
    argv = commit_argv(repo, message)
    if "--no-verify" in argv:
        raise CommitRejected("refusing --no-verify")
    completed = subprocess.run(argv, capture_output=True, text=True, check=False)
    if completed.returncode != 0:
        detail = (completed.stderr.strip() + "\n" + completed.stdout.strip()).strip() or "git commit failed"
        raise CommitRejected(detail)
    return completed


def stage_commit(repo, subject, issue_id, run_id):
    """Commit with the issue id and the run id from the stage context."""
    if not issue_id or not run_id:
        raise CommitRejected("commit message needs Issue and Run")
    message = "%s\n\nIssue: %s\nRun: %s\n" % (subject, issue_id, run_id)
    return commit_message(repo, message)


def _trailer(message, name):
    prefix = name + " "
    for line in message.splitlines():
        if line.startswith(prefix) and line[len(prefix):].strip() != "":
            return True
    return False
