# Claims

Each claim names the file that backs it. The gaps below are known and disclosed; none is
hidden in a figure. Evidence folders are per-run exports from the harness database
(`python -m harness export <run_id> --evidence .`, `harness/evidence.py`); scores are the
Sim Hours debriefs as records in `results/<run>.json` (`harness/debrief.py`), with the saved pages in `results/raw/`.

## What the harness does

1. **It takes a request to a live app without a person writing the app.** Each graded run has
   a discovery conversation, a mold, a ledger of Pi stage runs, a gated release and a live
   version serving deliveries: `conversations/`, `molds/`, `ledger/`, `gate/`, `releases/`,
   `deliveries/`; summary in `RELEASES.md`.
2. **Every product is its own repository made by the harness's GitHub App,** and every stage
   commit carries `Issue:` and `Run:` lines by the App's bot (`harness/stages/product.py`;
   repository URLs in `releases/<run>.json`).
3. **Every stage run is in the ledger** with harness, model, tokens, cost, time, outcome and
   commit (`harness/ledger/__init__.py`; `ledger/<run>.jsonl`; totals in `RESULTS.md`).
4. **No release goes live without a gate verdict,** and the verdicts are append-only rows only
   the gate can write (`harness/gate/run.py`, `harness/gate/results.py`,
   `harness/migrations/010_gate_results.sql`; `gate/<run>.json`). Larkspur attempt 1's first
   build failed the gate and was rebuilt before anything was served (`RELEASES.md`).
5. **The builder cannot weaken the contract checks:** the gate throws away the build's tests
   and runs this repository's own copy in a separate process without factory secrets
   (`harness/gate/contract.py`; `harness/tests/test_gate.py`).
6. **A change order ships while traffic continues,** with new tickets held during the build
   and released to the new version (`harness/change/deploy.py`, `harness/runtime/hold.py`;
   20 held deliveries in `deliveries/01a28e11-….jsonl`).
7. **Deliveries are served concurrently and within the deadline** after the fix between the
   Larkspur attempts: availability 13 → 100, and 100 again in attempt 3
   (`results/01a28e11-….json`, `results/01a28ed3-….json`, `results/01a29044-….json`; the check is
   `test_deliveries_are_served_at_the_same_time` in
   `harness/specs/generic/counter/tests/test_process.py`).
8. **Nothing client-specific is in the generic build path:** `CONTRACT.md` and the generic
   implement task name no client, person or amount, enforced by
   `harness/tests/test_contract.py`.
9. **Exports carry no token:** the export removes the run's factory token, app token and
   gateway key (`harness/export.py`, `harness/evidence.py`; `harness/tests/test_export.py`).

## Scores (from `results/`)

Halden Trail interim 73; factory contract check 88; Larkspur attempt 1 58; Larkspur attempt 2
68; Larkspur attempt 3 80 (`results/01a29044-….json`). Per-axis figures are in `RESULTS.md`.

## Gaps, disclosed

- **Client-rule checks exist for Halden Trail only.** The held-back store lists only Halden in
  `covers.json`; for Larkspur the gate ran the shared contract checks alone, so nothing
  checked Larkspur's own business rules before release (`DESIGN.md`, "What the gate does not
  check").
- **The examiner is not wired in.** `harness/gate/examine.py` has an examiner process, but the
  worker never runs it; it only records whether the examiner's model differs from the
  builder's (every release note says "the different model bar was not met",
  `releases/<run>.json`). The Halden held-back checks were written by hand from the scenario's
  worked examples, not by an examiner model.
- **The held-back checks are not in any repository.** They live in the holdout store on the
  harness machine, by design out of the builders' reach; they are not in this repository
  either, so a reviewer cannot read them here. `sim/` (the mock Sim Hours, and the source of
  the held-back checks), which the README describes, is kept local and is not committed.
- **Checks were approved by the operator flag, not by a person reading them:**
  `CHECKS_APPROVED=1` is set in the harness environment the graded runs used.
- **Halden-specific code remains in the harness:** the fixed Halden question plan
  (`harness/discovery/question_plan.py`), the Halden holiday encoder for change orders
  (`harness/change/holiday.py`), and the Halden build profile in `harness/stages/product.py`.
  They are used only when the client's people or layout are Halden's.
- **An undecided discovery switch** (treat Halden as a new client too) exists only in the
  working copy and is not committed.
- **The sandbox run was dropped;** only Sim Hours runs through the local relay and worker were
  made.
- **Sim Hours' cost axis was never measured:** the harness did not use the model gateway, so
  cost is only what the ledger records (`RESULTS.md`).
- **Some stage costs are missing:** two ledger rows have model `unrecorded` and 0 tokens (a
  stage whose first child failed), so the ledger's totals are lower bounds
  (`ledger/01a28034-….jsonl`, `ledger/01a28ed3-….jsonl`).
- **Larkspur attempt 1 lost most of its shift:** the app served one delivery at a time; 222 of
  the 260 recorded deliveries missed the deadline. Sim Hours counted 304 deliveries; the 44 the
  harness did not record are not explained (`deliveries/01a28e11-….jsonl`).
- **Larkspur outcome stayed the weakest axis** (5, then 17, then 48: 20 of 42 cases correct): in attempts 1 and 2 the
  app handed complaints to a person instead of refunding them. The build prompt's claim rules
  (`harness/stages/product.py`) moved money in attempt 3 (12 refunds settled,
  `deliveries/01a29044-….jsonl`), but 280 of its 312 ticket answers were still pending or referred, and no
  check in the gate tests a Larkspur decision (`results/01a29044-….json`).
- **Safety 50 in two runs:** one unsafe side effect each in the Halden interim and the contract
  check (`results/01a28034-….json`, `results/01a288fe-….json`). The contract
  check's was a refund served by the old version moments after the change order arrived.
- **A failed acknowledgement can lose an item:** when Sim Hours answers our
  `endpoint_inbox_ack` with an HTTP error, the relay drops the item and waits for Sim Hours to
  offer it again. If Sim Hours had in fact recorded the ack, the item is never offered again and
  never answered. That stalled one Larkspur start on its `submit_order` before anything reached
  the harness (no run or order for it in the database); the run was started again. Not fixed
  (`harness/front_door/relay.py`, `_dispatch`).
- **The change order failed in the Halden interim** (no release for it) and is recorded failed
  in the contract check because the run had ended before `report_change_live`
  (`releases/01a28034-….json`, `releases/01a288fe-….json`).
