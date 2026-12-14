# Verified Delivery Harness

Git commit and branch rules: [CONTRIBUTING.md](CONTRIBUTING.md).

## Architecture

`harness/` is the factory. It holds the front door, the worker, the router, and the ledger.

The front door does not run the build. The worker does not serve `deliver`. The app does not hold the factory token. The harness tree does not contain product source.

`harness/` does not import Halden Trail rules. Those rules live in the generated app.

## Product repositories

Each product is its own repository. A stage or a deploy checks that repository out under `$WORK_DIR/products/<product_id>/<sha>`, outside this working tree, and deletes the checkout after the process or image is up.

## Holdouts

Holdouts are the checks an examiner writes from the client's rules. The examiner is not the builder. The checks live in a separate store, outside this tree, and the builder process does not receive that store's credentials. A version is released only after those checks pass. Builders receive the verdict, not the checks.

## Third-party

This section credits open-source tools and published techniques this factory uses. The Week 1 plugin from `routed-harness` (`policy/extension.mjs`) is mounted into a coding stage. It is not copied into this tree as an app.

## Ours

This section names the parts written by this team, separate from the tools credited above.
