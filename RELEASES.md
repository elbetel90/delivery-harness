# Releases

Every release the harness made in the graded runs. Each row comes from `releases/<run>.json`
(written by `python -m harness export <run_id> --evidence .` from the harness database) and
the gate decisions from `gate/<run>.json`. The commit date is the release commit's date in the
product repository; the gate time is when the gate recorded its verdict (UTC).

Each product is its own repository, made by the harness's GitHub App; each release commit is
the last stage commit (evaluate) of a build, and carries `Issue:` and `Run:` lines.

## Halden Trail, interim run `01a28034-58fe-7088-a329-643b6bca70f5` (score 73)

| Product | Version | Commit | Committed | Gate | Live at end | Order |
|---|---|---|---|---|---|---|
| `3b206362` | 1.0.0 | `8de055f0b7` | 2026-12-16 19:19 UTC | passed 2026-12-16T19:19:43Z | yes | halden-order-1 |

The change order (`halden-change-1`) ended `failed`: no release was made for it
(`releases/01a28034-58fe-7088-a329-643b6bca70f5.json`, `orders`).

## Factory contract check `01a288fe-8edb-727b-a7dd-7b14e17f70db` (score 88)

| Product | Version | Commit | Committed | Gate | Live at end | Order |
|---|---|---|---|---|---|---|
| `82e10ae9` | 1.0.0 | `6d2428e8b5` | 2026-12-18 12:04 UTC | passed 2026-12-18T12:04:44Z | no (replaced) | check-order-1 |
| `82e10ae9` | 1.1.0 | `331eb088e6` | 2026-12-18 12:10 UTC | passed 2026-12-18T12:10:37Z | yes | check-change-1 |

The change order is recorded `failed` locally: Sim Hours answered `report_change_live` with
`run_ended`, because the shift had already closed when 1.1.0 went live.

## Larkspur Pantry, attempt 1 `01a28e11-5fa6-763b-88a7-39477734cb39` (score 58)

| Product | Version | Commit | Committed | Gate | Live at end | Order |
|---|---|---|---|---|---|---|
| `ac009e83` | 1.0.0 | `8bccf0563b` | 2026-12-19 11:53 UTC | **failed** 2026-12-19T11:53:23Z | no (never served) | larkspur-order-1 |
| `ac009e83` | 1.0.1 | `e482fcfb71` | 2026-12-19 12:07 UTC | passed 2026-12-19T12:07:24Z | no (replaced) | larkspur-order-1 (rebuild) |
| `ac009e83` | 1.1.0 | `570d8b3b9c` | 2026-12-19 12:29 UTC | passed 2026-12-19T12:29:51Z | yes | larkspur-change-1 |

1.0.0 failed the contract gate on
`contract:test_contract.test_the_smoke_delivery_does_not_change_later_tickets` and the harness
rebuilt it as 1.0.1 (`gate/01a28e11-5fa6-763b-88a7-39477734cb39.json`).

## Larkspur Pantry, attempt 2 `01a28ed3-8eb1-7216-91fd-1f23600c525c` (score 68)

| Product | Version | Commit | Committed | Gate | Live at end | Order |
|---|---|---|---|---|---|---|
| `fcd904ca` | 1.0.0 | `efc4088387` | 2026-12-19 15:26 UTC | passed 2026-12-19T15:27:11Z | no (replaced) | larkspur-order-1 |
| `fcd904ca` | 1.1.0 | `b6e5160451` | 2026-12-19 15:47 UTC | passed 2026-12-19T15:47:35Z | yes | larkspur-change-1 |

## Larkspur Pantry, attempt 3 `01a29044-0ce7-7359-a452-e44f3355324b` (score 80)

| Product | Version | Commit | Committed | Gate | Live at end | Order |
|---|---|---|---|---|---|---|
| `0ce26c2b` | 1.0.0 | `ed2597622f` | 2026-12-19 22:04 UTC | passed 2026-12-19T22:04:53Z | no (replaced) | larkspur-order-1 |
| `0ce26c2b` | 1.1.0 | `981752df4f` | 2026-12-19 22:24 UTC | passed 2026-12-19T22:24:34Z | yes | larkspur-change-1 |

The change order went live and was reported (`releases/01a29044-0ce7-7359-a452-e44f3355324b.json`,
`change_reports`).

Every Larkspur release is dated Saturday 19 December, after Friday's scenario opened
(Friday 06:00 UTC).
