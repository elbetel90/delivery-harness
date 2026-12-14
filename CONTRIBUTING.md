# Contributing

Rules for this repository. Product repositories created later use the same subject line and must also carry the trailers in [TASK-057](plans/TASK-057-commit-trailer-issue-and-run.md).

## Commit messages

```text
<type>: <imperative message>
```

The type is lowercase. One space follows the colon. The message is imperative, has no trailing period, and stays on one line. A body is optional and starts after a blank line.

| Type | Use |
|---|---|
| `feat` | New behavior |
| `fix` | A defect |
| `docs` | Docs only, including the breakdowns and plans |
| `chore` | Repo setup, ignore files, tooling, no product behavior |
| `test` | Tests only |
| `refactor` | Restructure that keeps behavior |
| `ci` | CI config |

```text
docs: add harness blueprint, task cards, and plans
feat: accept submit_order and store one row per order_id
chore: ignore product checkouts and local secrets
```

When a commit finishes a task card, put the id in the body. That commit also sets the plan and the card to `COMPLETED`:

```text
feat: accept submit_order and store one row per order_id

Task: TASK-013
```

## Branches

`main` and `develop` are the only bare names. Every other branch is `<type>/<kebab-case-name>`, using the same types as commits. A branch that implements one task card includes that id:

```text
feat/task-013-submit-order
docs/task-plans
fix/task-074-duplicate-request
chore/repo-ignore
```

`main` is the release line. `develop` is the integration line, cut from `main`. Work branches come off `develop`.

## Product repositories

A commit in a product repo keeps this subject line and must also include `Issue: <id>` and `Run: <run_id>`. The stage wrapper rejects the commit when either trailer is missing. This file does not replace that check.
