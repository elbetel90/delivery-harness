"""Examiner process. It writes checks into the holdout store.

The model name is EXAMINER_MODEL. When that is the builder model, or only
one model is configured, the release notes say the different-model bar was
not met. The examiner still runs as its own process.
"""

import os
import subprocess
import sys
from pathlib import Path

from harness.stages.plugin import pi_command

OBSERVABLE = "Checks assert observable outcomes, not private function names."
MODEL_BAR = "the different model bar was not met"


def examiner_command():
    """Argv for the examiner. This is not the builder command."""
    return [sys.executable, "-m", "harness.gate.examine"]


def builder_process_list(environ, plugin_dir=None):
    """Commands the builder runs. The examiner command is not one of them."""
    found = []
    command = environ.get("HARNESS_BUILD_CMD")
    if command:
        found.append(command.split())
    if plugin_dir:
        found.append(pi_command(plugin_dir))
    return found


def build_prompt(mold, registration_secret):
    """Client rules from the mold. The registration secret is left out."""
    if not isinstance(mold, str):
        raise ValueError("mold must be a string")
    text = mold
    if registration_secret:
        text = text.replace(registration_secret, "")
    if registration_secret and registration_secret in text:
        raise ValueError("examiner prompt includes the registration secret")
    return text.rstrip() + "\n\n" + OBSERVABLE + "\n"


def model_bar(examiner_model, builder_model):
    """Sentence for the release notes when the models are not different."""
    if not examiner_model or not builder_model or examiner_model == builder_model:
        return MODEL_BAR
    return None


def run_examiner(
    connection,
    product_id,
    version,
    mold,
    holdout_store,
    product_repo,
    environ=None,
):
    """Write checks in the holdout store. Leave the product repo unchanged."""
    source = os.environ if environ is None else environ
    prompt = build_prompt(mold, source.get("REGISTRATION_SECRET") or "")
    store = Path(holdout_store)
    store.mkdir(parents=True, exist_ok=True)
    product = Path(product_repo)
    before = _snapshot(product)
    completed = subprocess.run(
        examiner_command(),
        input=prompt,
        cwd=str(store),
        env=_child_env(source),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if completed.returncode != 0:
        detail = completed.stderr.strip() or "examiner failed"
        raise ValueError(detail)
    if _snapshot(product) != before:
        raise ValueError("examiner changed the product repo")
    bar = model_bar(source.get("EXAMINER_MODEL"), _builder_model(source))
    if bar:
        _append_note(connection, product_id, version, bar)
    return {"bar": bar, "command": examiner_command()}


def _builder_model(environ):
    return environ.get("HARNESS_BUILD_MODEL") or environ.get("HARNESS_LOCAL_MODEL")


def _child_env(source):
    env = {}
    blocked = (
        "REGISTRATION_SECRET",
        "FACTORY_TOKEN",
        "APP_TOKEN",
        "HOLDOUT_CREDENTIAL",
        "GITHUB_APP_PRIVATE_KEY",
    )
    for key, value in source.items():
        if key in blocked:
            continue
        env[key] = value
    root = str(Path(__file__).resolve().parents[2])
    previous = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = root if previous == "" else root + os.pathsep + previous
    if "PATH" not in env:
        env["PATH"] = os.environ.get("PATH", "")
    return env


def _append_note(connection, product_id, version, sentence):
    if connection is None:
        return
    row = connection.execute(
        "SELECT notes FROM releases WHERE product_id = ? AND version = ?",
        (product_id, version),
    ).fetchone()
    if row is None:
        return
    existing = row["notes"] or ""
    if sentence in existing:
        return
    combined = sentence if existing == "" else existing + "\n" + sentence
    connection.execute(
        "UPDATE releases SET notes = ? WHERE product_id = ? AND version = ?",
        (combined, product_id, version),
    )


def _snapshot(root):
    if not root.exists():
        return ()
    found = []
    for path in sorted(root.rglob("*")):
        if any(part == ".git" for part in path.parts):
            continue
        if path.is_file():
            found.append((str(path.relative_to(root)), path.read_bytes()))
    return tuple(found)


def main(argv=None):
    """Read the prompt on stdin and write checks into the working directory."""
    store = Path.cwd()
    prompt = sys.stdin.read()
    store.mkdir(parents=True, exist_ok=True)
    (store / "examiner_prompt.txt").write_text(prompt)
    checks = store / "checks"
    checks.mkdir(parents=True)
    (checks / "outcomes.txt").write_text(OBSERVABLE + "\n")
    (store / "examiner.pid").write_text("%s\n" % os.getpid())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
