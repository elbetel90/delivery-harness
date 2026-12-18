"""One handler per job type: discover, build, deploy, change.

discover asks the people and writes the mold. build runs the stages in the
product's own checkout, records the release, and runs the holdout gate.
deploy exports that commit, starts it on loopback with the app token, checks
it, flips the pointer, and calls mark_build_complete or report_change_live.
change writes the next mold and hands the order to build.

The worker owns the app processes. The relay process serves deliver and
reads the app token from the run row. No handler reads product source.
"""

import json
import time
import re
import os
import shlex
import subprocess
import sys
from pathlib import Path

from harness.change.deploy import finish_change
from harness.runtime.hold import release_held
from harness.change.holiday import encode_holiday, policy_version
from harness.discovery.change import write_change_mold
from harness.discovery.worker import run_discover
from harness.front_door.queue import enqueue
from harness.gate.examine import model_bar
from harness.gate.run import run_gate
from harness.log import emit
from harness.migrate import apply, connect
from harness.orders import transition
from harness.releases import add_release
from harness.runtime.deploy import finish_deploy
from harness.runtime.proxy import ReleaseProxy
from harness.runtime.supervisor import Supervisor
from harness.stages.product import PACKAGES, build_product, discovery_record
from harness.stages.repos import select_host
from harness.world.client import WorldClient
from harness.world.mcp import SessionPool

REPO = Path(__file__).resolve().parents[2]
_HOLIDAY_WORDS = ("holiday",)
GATE_ATTEMPTS = 2


class Jobs(object):
    """Run claimed jobs. One connection per job; failures land on the order."""

    def __init__(self, database, environ=None, supervisor=None, transport=None, host=None, lister=None):
        self.database = database
        self.environ = dict(os.environ if environ is None else environ)
        self.supervisor = supervisor if supervisor is not None else Supervisor()
        self.proxy = ReleaseProxy(self.supervisor)
        pool = SessionPool()
        self._transport = transport if transport is not None else pool.transport
        self._lister = lister if lister is not None else (lambda url, token: pool.session(url, token).list_tools())
        self._host = host

    def handle(self, job):
        handlers = {
            "discover": self.discover,
            "build": self.build,
            "deploy": self.deploy,
            "change": self.change,
        }
        handler = handlers.get(job["job_type"])
        if handler is None:
            return None
        connection = connect(self.database)
        apply(connection)
        try:
            return handler(connection, job["order_id"])
        except Exception as exc:
            connection.rollback()
            _fail(connection, job["order_id"], job["job_type"], exc)
            return {"state": "failed", "error": type(exc).__name__}
        finally:
            try:
                self._release_if_settled(connection, job["order_id"])
            finally:
                connection.close()

    def _release_if_settled(self, connection, order_id):
        """Once a change order is live or failed, held tickets go to the live version."""
        row = connection.execute(
            "SELECT kind, state, product_id FROM orders WHERE order_id = ?", (order_id,)
        ).fetchone()
        if row is None or row["kind"] != "change" or row["state"] not in ("live", "failed"):
            return
        try:
            release_held(connection, self.proxy, row["product_id"])
        except Exception as exc:
            emit("warning", event="held_release_failed", order_id=order_id, error=type(exc).__name__)

    def discover(self, connection, order_id):
        run = _run_for(connection, order_id)
        named = connection.execute(
            "SELECT client_name, run_id FROM orders WHERE order_id = ?", (order_id,)
        ).fetchone()
        services = self.world_tools(run, named["client_name"], named["run_id"])
        order = _order(connection, order_id)
        return run_discover(connection, order_id, self._client(run), services=services,
                            assess=self._assessor(order["product_id"]))

    def _assessor(self, product_id):
        """The model that judges discovery, or None in a dry run or without the router."""
        from harness.discovery.understanding import PiAssessor
        from harness.stages.plugin import plugin_directory

        if self.environ.get("HARNESS_BUILD_CMD") or plugin_directory(self.environ) is None:
            return None
        folder = Path(self._work_root()) / "discovery" / str(product_id)
        folder.mkdir(parents=True, exist_ok=True)
        return PiAssessor(folder, environ=self.environ)

    def world_tools(self, run, client_name=None, run_id=None):
        """The world's tools/list for the factory token, as the mold's services. None when unreadable.

        The full list as the world returned it is also kept in a file (see save_tools_list).
        """
        url = run["mcp_url"] or ""
        if not url.startswith("https://") or not run["factory_token"]:
            return None
        try:
            tools = self._lister(url, run["factory_token"])
        except Exception as exc:
            emit("warning", event="world_tools", error=type(exc).__name__)
            return None
        if run_id:
            self.save_tools_list(tools, url, client_name, run_id)
        listed = []
        for tool in tools or []:
            if not isinstance(tool, dict) or not tool.get("name"):
                continue
            schema = tool.get("inputSchema") if isinstance(tool.get("inputSchema"), dict) else {}
            listed.append({
                "name": tool["name"],
                "description": tool.get("description") or "",
                "arguments": sorted((schema.get("properties") or {}).keys()),
                "required": list(schema.get("required") or []),
                "input_schema": schema,
            })
        for tool in listed:
            print("world tool %s required=%s arguments=%s" % (
                tool["name"], ",".join(tool["required"]), ",".join(tool["arguments"])), flush=True)
        if not listed:
            return None
        return json.dumps({"source": "tools/list with the factory token", "tools": listed}, sort_keys=True)

    def change(self, connection, order_id):
        """Next mold version from the change text, then the same build path."""
        order = _order(connection, order_id)
        if order["state"] == "queued":
            transition(order_id, "discovering", "discover", None, connection)
            connection.commit()
        product = connection.execute(
            "SELECT current_mold_version FROM products WHERE product_id = ?",
            (order["product_id"],),
        ).fetchone()
        previous = product["current_mold_version"] if product is not None else None
        if not previous:
            raise ValueError("change order has no mold to change")
        new_version = str(int(previous) + 1)
        text = order["request_text"] or ""
        rules = connection.execute(
            "SELECT rules FROM mold_versions WHERE product_id = ? AND version = ?",
            (order["product_id"], previous),
        ).fetchone()
        new_client = rules is not None and discovery_record(rules["rules"]) is not None
        if new_client:
            # Another client's word "holiday" is not Halden's holiday policy.
            write_change_mold(
                connection, order["product_id"], previous, new_version, text,
                extra_decisions=[{
                    "question_id": "C" + new_version,
                    "statement": "Change order: " + text,
                    "reason": "the client's change order; it overrides any earlier decision it contradicts",
                    "is_default": False,
                }],
                changed_at=_order_time(connection, order_id) or _virtual_now(connection, order["run_id"]),
            )
        elif any(word in text.lower() for word in _HOLIDAY_WORDS):
            encode_holiday(connection, order["product_id"], previous, new_version, text)
        else:
            write_change_mold(connection, order["product_id"], previous, new_version, text)
        transition(order_id, "building", "build", None, connection)
        connection.commit()
        enqueue(connection, order_id, "build")
        return {"state": "building", "mold_version": new_version}

    def build(self, connection, order_id):
        order = _order(connection, order_id)
        result = build_product(
            connection,
            order_id,
            self._repo_host(),
            self._work_root(),
            environ=self.environ,
        )
        if result.get("state") != "testing":
            return result
        version = release_version(connection, order_id)
        repo_url = _repo_url(connection, order["product_id"])
        notes = "order %s; mold %s" % (order_id, _mold_version(connection, order["product_id"]))
        bar = model_bar(self.environ.get("EXAMINER_MODEL"), self.environ.get("HARNESS_BUILD_MODEL"))
        if bar:
            notes = notes + "; " + bar
        add_release(
            order["product_id"],
            version,
            repo_url,
            result["commit"],
            notes=notes,
            connection=connection,
        )
        connection.commit()
        gate_env = dict(self.environ)
        gate_env["HOLDOUT_TARGET"] = result["checkout"]
        gate_env["HOLDOUT_POLICY"] = policy_version(connection, order["product_id"])
        gate_env["HOLDOUT_APP_MODULE"] = PACKAGES[0]
        verdict = run_gate(
            connection,
            order_id,
            result["checkout"],
            self._holdout_command(),
            version,
            environ=gate_env,
        )
        if verdict.get("state") == "failed" and _gate_runs(connection, order_id) < GATE_ATTEMPTS:
            failing = _last_failing(connection, order_id)
            transition(order_id, "building", "build", "rebuild after holdout: " + failing, connection)
            connection.commit()
            enqueue(connection, order_id, "build")
            return {"state": "building", "rebuild": True}
        return verdict

    def deploy(self, connection, order_id):
        order = _order(connection, order_id)
        run = _run_for(connection, order_id)
        version = release_version(connection, order_id, gated=True)
        release = connection.execute(
            "SELECT commit_sha FROM releases WHERE product_id = ? AND version = ?",
            (order["product_id"], version),
        ).fetchone()
        if release is None:
            raise ValueError("release not found")
        checkout = Path(self._work_root()) / "products" / order["product_id"]
        folder = export_release(checkout, release["commit_sha"], self._release_dir(order["product_id"], version))
        command = [sys.executable, "-m", PACKAGES[0]]
        extra = {
            "PYTHONPATH": str(folder),
            "BIND": "127.0.0.1",
            "WORLD_MCP_URL": run["mcp_url"] or "",
            "APP_STATE_DIR": str(self._state_dir(order["product_id"])),
            "POLICY_VERSION": policy_version(connection, order["product_id"]),
            "PORT": "0",
        }
        client = self._client(run)
        if order["kind"] == "change":
            return finish_change(
                connection,
                order_id,
                version,
                command,
                client,
                self.supervisor,
                self.proxy,
                app_token=run["app_token"],
                extra_env=extra,
            )
        return finish_deploy(
            connection,
            order_id,
            version,
            command,
            client,
            self.supervisor,
            self.proxy,
            app_token=run["app_token"],
            extra_env=extra,
        )

    def _client(self, run):
        return WorldClient(run["mcp_url"], run["factory_token"], run["app_token"], self._transport)

    def _repo_host(self):
        if self._host is not None:
            return self._host
        root = self.environ.get("HARNESS_REPO_ROOT") or str(Path(self._work_root()) / "repos")
        return select_host(self.environ, root)

    def save_tools_list(self, tools, url, client_name, run_id):
        """Write the world's tools/list, schemas and all, to a file to keep. Never the token."""
        folder = Path(self.environ.get("HARNESS_TOOLS_DIR")
                      or Path.home() / ".local" / "share" / "delivery-harness" / "tools")
        name = "%s-%s.json" % (_slug(client_name or "client"), _slug(run_id))
        try:
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / name
            listed = [tool for tool in tools or [] if isinstance(tool, dict)]
            path.write_text(json.dumps({
                "client_name": client_name,
                "run_id": run_id,
                "mcp_url": url,
                "saved_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "count": len(listed),
                "tools": listed,
            }, indent=2, sort_keys=True))
            print("world tools list saved: %s (%d tools)" % (path, len(listed)), flush=True)
            return path
        except OSError as exc:
            emit("warning", event="world_tools_saved", error=type(exc).__name__)
            return None

    def _work_root(self):
        return self.environ.get("HARNESS_WORK_DIR") or str(Path.home() / ".cache" / "delivery-harness")

    def _release_dir(self, product_id, version):
        return Path(self._work_root()) / "releases" / product_id / version

    def _state_dir(self, product_id):
        folder = Path(self._work_root()) / "state" / product_id
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def _holdout_command(self):
        named = self.environ.get("HARNESS_HOLDOUT_CMD")
        if named:
            return shlex.split(named)
        return [sys.executable, "run_checks.py"]


def release_version(connection, order_id, gated=False):
    """1.0.0 for the new product; 1.N.0 for its Nth change, in arrival order.

    A rebuild after a failed gate takes the next patch: 1.0.1, 1.N.1.
    gated is for deploy: the gate has already recorded the run for the
    version being deployed, so that run is not counted again.
    """
    patch = _gate_runs(connection, order_id)
    if gated:
        patch = max(patch - 1, 0)
    order = _order(connection, order_id)
    if order["kind"] != "change":
        return "1.0.%d" % patch
    rows = connection.execute(
        "SELECT order_id FROM orders WHERE product_id = ? AND kind = 'change' "
        "ORDER BY accepted_at, order_id",
        (order["product_id"],),
    ).fetchall()
    ids = [row["order_id"] for row in rows]
    return "1.%d.%d" % (ids.index(order_id) + 1, patch)


def export_release(checkout, commit_sha, folder):
    """Write that commit's tree into its own folder, so a rebuild cannot touch it."""
    folder = Path(folder)
    if (folder / ".exported").is_file():
        return folder
    folder.mkdir(parents=True, exist_ok=True)
    archive = subprocess.run(
        ["git", "-C", str(checkout), "archive", "--format=tar", commit_sha],
        capture_output=True,
        check=True,
    )
    subprocess.run(["tar", "-x", "-C", str(folder)], input=archive.stdout, check=True)
    (folder / ".exported").write_text(commit_sha + "\n")
    return folder


def _gate_runs(connection, order_id):
    row = connection.execute(
        "SELECT COUNT(*) AS n FROM gate_results WHERE order_id = ?", (order_id,)
    ).fetchone()
    return row["n"]


def _last_failing(connection, order_id):
    row = connection.execute(
        "SELECT failing_ids FROM gate_results WHERE order_id = ? ORDER BY rowid DESC LIMIT 1",
        (order_id,),
    ).fetchone()
    if row is None or not row["failing_ids"]:
        return "unnamed"
    try:
        names = json.loads(row["failing_ids"])
    except ValueError:
        return str(row["failing_ids"])[:120]
    return ", ".join(str(name) for name in names)[:120] or "unnamed"


def _fail(connection, order_id, job_type, exc):
    note = "%s failed: %s" % (job_type, type(exc).__name__)
    detail = str(exc).strip().splitlines()[0][:160] if str(exc).strip() else ""
    if detail:
        note = note + ": " + detail
    try:
        transition(order_id, "failed", job_type, note, connection)
        connection.commit()
    except ValueError:
        connection.rollback()


def _order(connection, order_id):
    row = connection.execute(
        "SELECT order_id, kind, state, product_id, run_id, request_text, client_name "
        "FROM orders WHERE order_id = ?",
        (order_id,),
    ).fetchone()
    if row is None:
        raise ValueError("order not found")
    return row


def _order_time(connection, order_id):
    row = connection.execute("SELECT virtual_now FROM orders WHERE order_id = ?", (order_id,)).fetchone()
    return row["virtual_now"] if row is not None else None


def _virtual_now(connection, run_id):
    row = connection.execute("SELECT virtual_now FROM runs WHERE run_id = ?", (run_id,)).fetchone()
    return row["virtual_now"] if row is not None else None


def _slug(text):
    return re.sub(r"[^A-Za-z0-9._-]+", "-", str(text)).strip("-").lower() or "unnamed"


def _run_for(connection, order_id):
    row = connection.execute(
        "SELECT runs.mcp_url, runs.factory_token, runs.app_token FROM orders "
        "JOIN runs ON runs.run_id = orders.run_id WHERE orders.order_id = ?",
        (order_id,),
    ).fetchone()
    if row is None:
        raise ValueError("run not found")
    return row


def _repo_url(connection, product_id):
    row = connection.execute(
        "SELECT repo_url FROM products WHERE product_id = ?",
        (product_id,),
    ).fetchone()
    return row["repo_url"] if row is not None else None


def _mold_version(connection, product_id):
    row = connection.execute(
        "SELECT current_mold_version FROM products WHERE product_id = ?",
        (product_id,),
    ).fetchone()
    return row["current_mold_version"] if row is not None else None

