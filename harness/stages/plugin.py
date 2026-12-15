"""One fresh Pi process per stage. The plugin stays outside this tree.

The starting tier is assigned before the process starts. A later suggestion
that costs more than staying is still refused by the plugin. Ledger cost is
provider usage. The planning stay and switch numbers are not that cost.
"""

import json
import os
import subprocess
from pathlib import Path

WRITE_MULTIPLIER = "1.25"
SWITCH_RULE = "no-switch-when-switch-costs-more"


def plugin_directory(environ=None):
    """Return the pinned policy directory, or None when it is not installed."""
    source = os.environ if environ is None else environ
    configured = source.get("ROUTED_HARNESS_POLICY")
    if configured:
        return Path(configured)
    default = Path("/opt/routed-harness/policy")
    if (default / "evaluate.mjs").is_file():
        return default
    return None


def pi_command(plugin_dir, pi_bin="pi"):
    """Argv for one fresh Pi process. The extension is the pinned plugin."""
    extension = Path(plugin_dir) / "extension.mjs"
    return [pi_bin, "--extension", str(extension)]


def passed_environment(source):
    """Copy of the environment with factory, app, and holdout secrets removed."""
    env = {}
    for key, value in source.items():
        if _forbidden(key):
            continue
        env[key] = value
    return env


def stage_environment(source, tier):
    """Child environment for Pi. ROUTE_APPLY is on. The multiplier is not lowered."""
    if WRITE_MULTIPLIER != "1.25":
        raise ValueError("write_multiplier must stay 1.25")
    env = passed_environment(source)
    env["ROUTE_APPLY"] = "1"
    env["ROUTE_STAGE_TIER"] = tier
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
