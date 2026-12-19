# Design

How the delivery harness takes a client's request to a running, checked app and serves its
traffic. File paths are in this repository unless they say otherwise; evidence files are the
per-run exports (`conversations/`, `deliveries/`, `ledger/`, `gate/`, `releases/`, `molds/`)
and the Sim Hours debrief records in `results/` (raw pages in `results/raw/`).

## Processes

- **Relay** (`harness/front_door/relay.py`): polls Sim Hours' relay inbox, acknowledges each
  item and answers it. `describe`, `submit_order` and `order_status` are answered from the
  database; `deliver` is passed to the live app through the proxy. It never builds anything.
- **Worker** (`harness/worker/run.py`, `harness/worker/jobs.py`): runs the queued jobs
  `discover`, `build`, `gate`, `deploy` and `change`, one product at a time.
- **Stages** (`harness/stages/product.py`): analyse, plan, implement and evaluate, each one
  fresh Pi process in the product's own checkout, outside this tree.
- **Supervisor and proxy** (`harness/runtime/supervisor.py`, `harness/runtime/proxy.py`): start
  each release on loopback with the app token and send each delivery to the live version.
- One SQLite database is shared by relay and worker; the ledger, releases, deliveries and
  gate results live in it and are exported per run with
  `python -m harness export <run_id> --evidence .` (`harness/evidence.py`).

## Discovery and the mold

`harness/discovery/worker.py` calls `view` for the brief and the people, then asks questions
with `ask_person` until the business is understood or 60 questions are used
(`harness/discovery/understanding.py`). Round 1 asks every core area and every changing tool,
and (since PR #37, after Larkspur attempt 2 left one of four people unasked) every person
the view lists at least once. Later rounds ask what a model
assessment of the answers still finds open. The read tools are sampled on the practice copy
(`harness/discovery/samples.py`). What people said, the open points with a safe default, the
world's tools and the samples are written into the product's `mold.json`
(`molds/<run>.json`; the conversations are in `conversations/<run>.md`).

Halden Trail's discovery uses a fixed question plan (`harness/discovery/question_plan.py`)
from the interim; every other client goes through the understanding loop.

## Build and traceability

`harness/stages/product.py` makes one repository per product with the harness's GitHub App
(`GITHUB_APP_ID`, installation token; never the user's identity) and checks it out under the
work directory. Each stage opens an issue and makes one commit with `Issue:` and `Run:` lines,
committed as the App's bot. Each stage run is one ledger row: product, stage, harness, model,
tokens, cost, time, outcome, commit (`harness/ledger/__init__.py`, exported to
`ledger/<run>.jsonl`). The model for each stage is chosen by the Week 1 policy plugin mounted
into Pi (README, Third-party).

For a client other than Halden, the build reads `CONTRACT.md` (the Factory contract every
client shares, `harness/specs/generic/CONTRACT.md`) and the generic implement task in
`harness/stages/product.py`. Neither names any client; `harness/tests/test_contract.py` fails
if a client's name or amount appears in them.

### One commit traced end to end

Larkspur attempt 2's change order, release 1.1.0, from the files a reviewer can open:

| Step | What it is | Where it is recorded |
|---|---|---|
| Commit | `b6e5160451` "record implement" in https://github.com/elbetel90/fcd904ca-7dbe-45a5-8acf-afb853b2fbe5 | `releases/01a28ed3-….json` (`repo_url`, `commit_sha`) |
| Who made it | `elbetel-delivery-harness[bot]`, the harness's GitHub App, not a person | the commit's author line |
| Issue | `Issue: 3`, the implement stage's issue in that product repository | the commit message |
| Run | `Run: 01a28ed3-8eb1-7216-91fd-1f23600c525c`, Larkspur attempt 2 | the commit message |
| Routing | implement stage on tier_3, 1,094 tokens, 0.000624 USD, 187 s | `ledger/01a28ed3-….jsonl`, the row whose `commit` is `b6e5160451…` |
| Release | 1.1.0 for order `larkspur-change-1`, the commit the release was cut from | `releases/01a28ed3-….json`, `RELEASES.md` |
| Gate | passed, 2026-12-19T15:47:35Z, no failing ids | `gate/01a28ed3-….json` |
| Traffic | every delivery it answered carries `served_by_version: 1.1.0` | `deliveries/01a28ed3-….jsonl` |

The same lookup works for any release: its `commit_sha` in `releases/` leads to the commit's
`Issue:` and `Run:` lines, and the ledger row with that `commit` gives the model, tokens, cost and
time. Every ledger row has the commit its stage made, except a stage that failed before
committing (`unrecorded`, see RESULTS.md).

## Checks and the gate

`harness/gate/run.py` decides every release. Two sets of checks exist:

1. **Contract checks**, in this repository:
   `harness/specs/generic/counter/tests/test_process.py`. They test the Factory contract every
   client shares, never one client's rules. The gate (`harness/gate/contract.py`) copies the
   build to a temporary folder, removes the build's own tests and any database it left, puts
   in this repository's clean copy, and runs it in a separate process with no factory secrets.
   The builder cannot weaken them: its copy of the tests is thrown away.
2. **Held-back checks**, outside every repository, in the holdout store
   (`~/.local/share/delivery-harness/holdout` on the harness machine). They are run from the
   store against the built app and a private copy of the world, and return only a verdict
   (pass, failing ids). The store lists the clients it covers in `covers.json`; today that is
   Halden Trail only. For any other client the contract checks are the whole gate.

A failing verdict sends the order back to build once (`GATE_ATTEMPTS = 2` in
`harness/worker/jobs.py`); a pass releases the version once the checks are approved
(`CHECKS_APPROVED=1` is set by the operator; it is never read from a product repo). Every
verdict is an append-only row that only the gate can write (`harness/gate/results.py`,
migration `010_gate_results.sql`), exported to `gate/<run>.json`.

### Each check, the rule it covers, and what it would miss

| Check | Rule it covers | What it would miss |
|---|---|---|
| `test_a_factory_token_or_registration_secret_exits_before_listen` | the app never runs holding a factory secret | a secret read from a file later |
| `test_health_smoke_and_the_app_token` | health probe, smoke delivery declined, app token required, every delivery kind answered (ticket, webhook events, unknown event, unknown job), an unknown kind rejected | whether a handled answer is the *right* business decision |
| `test_the_smoke_delivery_does_not_change_later_tickets` | the smoke delivery calls no world tool, and a real ticket after it still reaches the world | what the app does with that ticket |
| `test_deliveries_are_served_at_the_same_time` | six tickets sent at once against a world taking 1 s per call answer about as fast as one (CONTRACT.md: deliveries arrive together, deadlines run from when they were sent) | a lock held only under heavier load than six |
| `test_the_app_writes_nothing_into_its_own_folder` | the app keeps its files in `APP_STATE_DIR`, so no database ships with a release | files written outside both folders |
| Halden held-back checks (17 worked tickets, a re-send, a duplicate approval) | Halden's return rules end to end: refund amounts, approvals, statuses, replies, exactly once | any rule not among the 17 cases; any other client |

**What the gate does not check for a new client:** that client's own business rules. Larkspur's
releases passed the contract checks and then answered every complaint by handing it to a
person (`results/01a28ed3-….json`: outcome 7 of 42); no check the gate ran could see that.

## Deployment, traffic and the change-over

- **Deploy** (`harness/runtime/deploy.py`): the release is exported from its commit into its
  own folder, started on loopback with the app token and `APP_STATE_DIR`, health-probed,
  smoke-tested, and only then made live by moving the live pointer
  (`harness/runtime/flip.py`, one transaction). Then `mark_build_complete` is called.
- **Traffic**: each `deliver` the relay receives is sent by the proxy to the version the live
  pointer names, and its answer recorded (`deliveries/<run>.jsonl`, with `served_by_version`).
- **Duplicate request ids**: a delivery is keyed by `(product_id, request_id)`, unique in the
  `deliveries` table (`harness/migrations/001_schema.sql`). The first time an id arrives, a row is
  reserved in one transaction, the app is called, and its answer is stored as `first_result`
  (`harness/front_door/deliver.py`, `_reserve`). A repeat of an id already answered, such as
  Sim Hours' retry after a timeout, gets that stored answer without the app being called again.
  Inside the app, every world call that changes something carries an `idempotency_key`
  (`harness/specs/generic/CONTRACT.md`), so the world applies a repeated call only once. A webhook is kept the same way by its `webhook-id`
  (`harness/front_door/relay.py`, `AnswerMemory`). Sim Hours' exactly_once axis was 100 in every
  run (`results/<run>.json`).
- **Change-over** (`harness/change/deploy.py`, `harness/runtime/hold.py`): a change order is
  built and gated like a new product. While it builds, a new `ticket.created` delivery is
  answered `deferred` at once and kept, so a ticket opened after the change is never decided
  under the old rules. The new version is started *beside* the old one; the old process keeps
  running. After its health check the pointer moves, a smoke delivery must be declined (else
  the pointer moves back and the change fails), `report_change_live` is called, and every kept
  delivery is sent to the version that is live then. A change older than 8 minutes no longer
  holds anything, so a stuck build cannot keep tickets waiting.
- **A delivery that arrives during the switch**: one already sent to the old version finishes
  on the old process, which is still running; one that arrives after the pointer moves goes
  to the new version; a new ticket that arrives while the change is still building is held
  and released to the new version. Example: Larkspur attempt 1 held tickets for its change
  and released them to 1.1.0 (`deliveries/01a28e11-….jsonl`, summaries starting "held for the
  change order").
