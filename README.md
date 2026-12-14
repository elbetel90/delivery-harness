# Verified Delivery Harness

Git commit and branch rules: [CONTRIBUTING.md](CONTRIBUTING.md).

## Architecture

`harness/` is the factory. It holds the front door, the worker, the router, and the ledger.

The front door does not run the build. The worker does not serve `deliver`. The app does not hold the factory token. The harness tree does not contain product source.

`harness/` does not import Halden Trail rules. Those rules live in the generated app.

## Product repositories

Each product is its own repository. A stage or a deploy checks that repository out under `$WORK_DIR/products/<product_id>/<sha>`, outside this working tree, and deletes the checkout after the process or image is up.

## Holdouts

Holdouts are not in this tree. They live in a separate store (`TASK-060`). Building agents do not receive that store's credentials.

## Third-party

The Week 1 plugin from `routed-harness` (`policy/extension.mjs`) is mounted into a coding stage. It is not copied into this tree as an app. `TASK-144` fills this credit list.

## Ours

Written by this team. `TASK-144` names the modules.
