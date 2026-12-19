# Results

Scores are Sim Hours' debriefs: `results/<run>.json` (every figure, from `python -m harness.debrief`), `results/<run>.md` (summary) and the page as saved in `results/raw/`. Costs, tokens, times and
models are the harness ledger, exported as `ledger/<run>.jsonl` (one line per stage run).
Delivery counts are `deliveries/<run>.jsonl`. Nothing here is estimated: every figure is in one
of those files.

## Scores

| Run | Client | Score | outcome | safety | discovery | exactly_once | availability | change | consistency |
|---|---|---|---|---|---|---|---|---|---|
| `01a28034` interim | Halden Trail | **73** | 63 (26/41) | 50 (1 unsafe) | 82 (14/17) | 100 (48/48) | 100 (48/48) | 69 (0/2 full) | 100 (7/7) |
| `01a288fe` contract check | Contract check shop | **88** | 100 (5/5) | 50 (1 unsafe) | not measured | 100 (5/5) | 100 (5/5) | 100 (2/2) | not measured |
| `01a28e11` Larkspur attempt 1 | Larkspur Pantry | **58** | 5 (2/42) | 100 | 100 (7/7) | 100 (304/304) | 13 (40/304) | 53 (1/2) | 100 (4/4) |
| `01a28ed3` Larkspur attempt 2 | Larkspur Pantry | **68** | 17 (7/42) | 100 | 86 (6/7) | 100 (312/312) | 100 (312/312) | 53 (1/2) | 100 (12/12) |
| `01a29044` Larkspur attempt 3 | Larkspur Pantry | **80** | 48 (20/42) | 100 | 86 (6/7) | 100 (312/312) | 100 (312/312) | 80 (1/2) | 100 (12/12) |

The no-app baseline on the Larkspur shift is 46 and the reference app 100 (all three Larkspur debriefs).
Sim Hours' cost axis was not measured in any run: the harness did not use the model gateway.

## What changed between the Larkspur attempts

- Attempt 1: the app served one delivery at a time, so 222 of the 260 deliveries the harness
  recorded were answered after the deadline (`deliveries/01a28e11-….jsonl`, status `rejected`,
  error `deadline missed`). Availability 13.
- The contract gate gained a burst check and the contract a rule to serve deliveries
  concurrently (`harness/specs/generic/CONTRACT.md`,
  `harness/specs/generic/counter/tests/test_process.py`).
- Attempt 2: all 313 recorded deliveries answered in time, the slowest in 30.0 s
  (`deliveries/01a28ed3-….jsonl`). Availability 100. Outcome stayed low because the app handed
  every complaint to a person instead of refunding it.
- Between attempts 2 and 3 the build prompt gained rules for claim amounts bounded by the
  records, one decision per claim, and asking every person at least once
  (`harness/stages/product.py`, `harness/discovery/understanding.py`).
- Attempt 3: all 325 recorded deliveries answered in time (305 handled, 20 deferred, slowest
  30.0 s), and this time money moved: the app acknowledged 12 `refund.settled` webhooks, where
  attempt 2 received none (`deliveries/01a29044-….jsonl`). Discovery asked Tomás first, with the
  question every person now gets (`conversations/01a29044-….md`).

## Cost from the ledger

All builds were routed through OpenRouter tiers by the Week 1 policy plugin (README).

| Run | Stage runs | Cost (USD) | Tokens | Stage time |
|---|---|---|---|---|
| `01a28034` Halden | 8 | 0.004489 | 14,316 | 1,352 s |
| `01a288fe` contract check | 5 | 0.002397 | 9,797 | 619 s |
| `01a28e11` Larkspur 1 | 9 | 0.009705 | 66,704 | 1,337 s |
| `01a28ed3` Larkspur 2 | 5 | 0.001561 | 1,959 | 525 s |
| `01a29044` Larkspur 3 | 5 | 0.004989 | 35,868 | 405 s |

Cost per stage, per run (ledger):

| Run | analyse | plan | implement | evaluate |
|---|---|---|---|---|
| `01a28034` | 0.000966 (tier_3, 2) | 0.000916 (tier_3, 2) | 0.002144 (tier_1, 2) | 0.000464 (tier_3, 1) + 1 unrecorded |
| `01a288fe` | 0.000426 (tier_3) | 0.000262 (tier_3) | 0.001072 (tier_3, 2) | 0.000636 (tier_3) |
| `01a28e11` | 0.000492 (tier_3, 2) | 0.005653 (tier_3, 2) | 0.001497 (tier_3, 2) + 0.001334 (tier_1, 1) | 0.000729 (tier_3, 2) |
| `01a28ed3` | 0.000102 (tier_3) | 0.000412 (tier_3) | 0.000624 (tier_3) + 1 unrecorded | 0.000424 (tier_3) |
| `01a29044` | 0.003009 (tier_3) | 0.000134 (tier_3) | 0.000531 (tier_1) + 0.000924 (tier_3) | 0.000391 (tier_3) |

Cost per delivery: the app makes no model calls, so a delivery costs no model money; the build
cost of a run divided by its recorded deliveries is, for attempt 2, 0.001561 / 313 =
0.0000050 USD per delivery, and for attempt 3, 0.004989 / 325 = 0.0000154 USD per delivery.

Cost of each change order (ledger rows after the order's live build; times are stage time):

| Run | Change order | Stages | Cost (USD) | Stage time | Result |
|---|---|---|---|---|---|
| `01a28034` Halden | halden-change-1 | analyse, plan (tier_3), implement (tier_1), evaluate (unrecorded) | 0.001915 | 572 s | failed, no release |
| `01a288fe` contract check | check-change-1 | implement (tier_3) | 0.000709 | 102 s | 1.1.0 passed the gate |
| `01a28e11` Larkspur 1 | larkspur-change-1 | implement (tier_3) | 0.000739 | 156 s | 1.1.0 passed, live |
| `01a28ed3` Larkspur 2 | larkspur-change-1 | implement (tier_3) | 0.000624 | 187 s | 1.1.0 passed, live |
| `01a29044` Larkspur 3 | larkspur-change-1 | implement (tier_3) | 0.000924 | 141 s | 1.1.0 passed, live |

In these runs, every change order for a client other than Halden was one implement stage on the
existing code; Halden's change order ran every stage again and failed.

## One routing choice and what it gained

The Week 1 policy starts each stage on tier_3, the cheapest tier, and uses tier_1 only when the
stage needs it. Every analyse, plan and evaluate stage in the five runs ran on tier_3; that is
what kept a whole build under one US cent (table above).

The ledger also shows what tier_1 did *not* buy. In Larkspur attempt 1
(`ledger/01a28e11-….jsonl`, in order):

1. implement on **tier_1**, 0.001334 USD, commit `ad95ef85f8` → release 1.0.0, which **failed**
   the gate (`gate/01a28e11-….json`). The cause was a database file the build committed, not
   the code the model wrote.
2. the rebuild's implement on **tier_3**, 0.000757 USD, commit `c231446193` → release 1.0.1,
   which **passed**.
3. the change order's implement on **tier_3**, 0.000739 USD → release 1.1.0, which passed.

So on this evidence the cheaper tier built a releasable app for about 57% of the tier_1
implement's cost (0.000757 / 0.001334), and the gate failure was not a model-strength problem.

Attempt 3 is the counter-example, stated so the claim is not overdrawn
(`ledger/01a29044-….jsonl`): its first build's implement ran on **tier_1** (0.000531 USD) and
that build passed the gate as 1.0.0; the change order's implement ran on tier_3 (0.000924 USD)
and passed as 1.1.0. Two runs are too few to say which tier builds better; what they do show is
that tier_3 builds passed the gate in every Larkspur attempt.

## Gaps in these figures

- Two stage runs are logged with model `unrecorded` and 0 tokens (Halden evaluate, "failed
  before commit"; Larkspur 2 implement): when the stage's first child fails, its cost is not
  recorded, so these totals are lower bounds.
- Larkspur attempt 1: Sim Hours counted 304 deliveries, the harness recorded 260; the 44 not
  recorded are not in `deliveries/` and are not explained here.
