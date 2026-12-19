"""One fresh Pi process per stage. The plugin stays outside this tree.

The first message is the stage task. The plugin classifies that message.
This module does not set ROUTE_STAGE_TIER. Ledger cost is provider usage.
The planning stay and switch numbers are not that cost.
"""

import json
import os
import subprocess
from pathlib import Path

WRITE_MULTIPLIER = "1.25"
SWITCH_RULE = "no-switch-when-switch-costs-more"
PI_PROVIDER = "openrouter"
PI_MODEL = "nvidia/nemotron-3-ultra-550b-a55b:free"


# The Week 1 routed-harness checkout on the operator's machine.
LOCAL_POLICY = Path.home() / "projs" / "10-academy" / "routed-harness" / "policy"


def plugin_directory(environ=None):
    """Return the pinned policy directory, or None when it is not installed.

    ROUTED_HARNESS_POLICY wins; then /opt/routed-harness/policy; then the
    operator's local routed-harness checkout. The build and discovery both
    find the router through here.
    """
    source = os.environ if environ is None else environ
    configured = source.get("ROUTED_HARNESS_POLICY")
    if configured:
        return Path(configured)
    default = Path("/opt/routed-harness/policy")
    if (default / "evaluate.mjs").is_file():
        return default
    if (LOCAL_POLICY / "extension.mjs").is_file():
        return LOCAL_POLICY
    return None


def pi_command(plugin_dir, pi_bin="pi"):
    """Argv for one fresh Pi 1.8.0 process. --print is what makes the process exit.

    Without --print this binary waits for an interactive session.
    """
    extension = Path(plugin_dir) / "extension.mjs"
    return [
        pi_bin,
        "--extension",
        str(extension),
        "--provider",
        PI_PROVIDER,
        "--model",
        PI_MODEL,
        "--no-session",
        "--print",
    ]


def openrouter_key():
    """The operator key. Empty when the file is missing. The value is not logged."""
    path = Path.home() / ".config" / "openrouter" / "key.txt"
    try:
        return path.read_text().strip()
    except (OSError, UnicodeError):
        return ""


def applied_line(plugin_dir, trial_id):
    """The trial line that actually ran. Later matching lines replace earlier ones."""
    path = Path(plugin_dir) / "trials" / ("%s.jsonl" % trial_id)
    if not path.is_file():
        return None
    chosen = None
    for raw in path.read_text().splitlines():
        if raw.strip() == "":
            continue
        try:
            item = json.loads(raw)
        except ValueError:
            continue
        if item.get("applyModel") is True and not item.get("applyError"):
            chosen = item
    return chosen


def passed_environment(source):
    """Copy of the environment with factory, app, and holdout secrets removed."""
    env = {}
    for key, value in source.items():
        if _forbidden(key):
            continue
        env[key] = value
    return env


def stage_environment(source, tier=None):
    """Child environment for Pi. ROUTE_APPLY is on. The tier argument is ignored.

    The plugin classifies the first message, so ROUTE_STAGE_TIER is removed.
    ROUTE_ENGINE is removed so the hosted classifier is the one that runs.
    """
    del tier
    if WRITE_MULTIPLIER != "1.25":
        raise ValueError("write_multiplier must stay 1.25")
    env = passed_environment(source)
    env["ROUTE_APPLY"] = "1"
    env.pop("ROUTE_STAGE_TIER", None)
    env.pop("ROUTE_ENGINE", None)
    env.pop("ROUTE_WRITE_MULTIPLIER", None)
    return env


def fresh_session(tier, ticket_text="", tool_paths=None):
    """A new process whose current tier is the stage assignment, not a suggestion."""
    return {
        "off": False,
        "prefixTokens": 0,
        "ticketText": ticket_text,
        "toolPaths": list(tool_paths or []),
        "testsFailed": False,
        "sameRegionEditedTwice": False,
        "lastTwoPassed": False,
        "idleMin": 0,
        "prefixUnchanged": False,
        "lastTier": tier,
        "compaction": False,
        "freshContext": True,
        "wouldCrossCeiling": False,
        "current": {"tier": tier, "effort": "default"},
        "suggestion": {"tier": tier, "effort": "default", "confidence": 1},
    }


def warm_session():
    """A warm prefix on tier_1 with an engine suggestion of tier_3."""
    return {
        "off": False,
        "prefixTokens": 60000,
        "ticketText": "",
        "toolPaths": [],
        "testsFailed": False,
        "sameRegionEditedTwice": False,
        "lastTwoPassed": False,
        "idleMin": 1,
        "prefixUnchanged": True,
        "lastTier": "tier_1",
        "compaction": False,
        "wouldCrossCeiling": False,
        "current": {"tier": "tier_1", "effort": "default"},
        "suggestion": {"tier": "tier_3", "effort": "low", "confidence": 0.86},
    }


def first_decision(plugin_dir, tier, ticket_text="", tool_paths=None):
    """Decide the first call. The assignment is policy, so the cost rule cannot undo it."""
    result = evaluate_session(
        plugin_dir, fresh_session(tier, ticket_text, tool_paths)
    )
    result["fromSuggestion"] = False
    return result


def evaluate_session(plugin_dir, session):
    """Run the pinned plugin's evaluate. This tree does not contain that policy."""
    script = Path(__file__).resolve().parent / "decide.mjs"
    completed = subprocess.run(
        ["node", str(script), str(plugin_dir), json.dumps(session)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if completed.returncode != 0:
        detail = completed.stderr.strip() or "evaluate failed"
        raise ValueError(detail)
    return json.loads(completed.stdout)


def evidence_line(decision, tokens):
    """JSONL fields the plugin records. Cost is not the planning switch number."""
    return {
        "tier": decision["tier"],
        "rule": decision["rule"],
        "tokens": tokens,
        "effort": decision["effort"],
        "fromSuggestion": decision.get("fromSuggestion", False),
    }


def _forbidden(key):
    upper = key.upper()
    if upper in (
        "FACTORY_TOKEN",
        "APP_TOKEN",
        "REGISTRATION_SECRET",
        "HOLDOUT_READ_URL",
        "HOLDOUT_CREDENTIAL",
        "MODEL_GATEWAY_KEY",
    ):
        return True
    return "HOLDOUT" in upper
