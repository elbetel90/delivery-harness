# Verified Delivery Harness

Git commit and branch rules: [CONTRIBUTING.md](CONTRIBUTING.md).

## Submission documents

- [DESIGN.md](DESIGN.md): the processes, where the checks live and what each one misses, the gate rule, and the change-over.
- [RELEASES.md](RELEASES.md): every release of the graded runs, with its commit and gate verdict.
- [RESULTS.md](RESULTS.md): scores, cost per run, stage and delivery, and one routing choice.
- [CLAIMS.md](CLAIMS.md): what the harness does, each claim with the file behind it, and the gaps.

The evidence they cite is exported from the harness database, one file per run in each folder:

```sh
python3 -m harness export <run_id> --evidence .        # conversations/ deliveries/ ledger/ gate/ releases/ molds/
python3 -m harness.debrief <saved-debrief.md> --out results --evidence .   # results/<run>.json and .md
```

`results/raw/` holds the Sim Hours debrief pages as saved; `results/<run>.json` is read from them.

## Reachability

Register with Relay. The harness connects out to Sim Hours. No public hostname is required.

```sh
cp .env.example .env
python3 -m harness.front_door.relay
```

Fill `SIMHOURS_RELAY_KEY` and `HARNESS_RELAY_URL` in `.env`. The client reads the key from the environment and does not log it. On startup it fills unset names from `.env`. A name already set in the shell wins.

A separate process can listen on HTTP at `127.0.0.1`. It does not terminate TLS. `GET /health` returns `ok` when that process is up. Product app ports bind to loopback as well.

```sh
./scripts/https-reach.sh 8080
```

`HARNESS_PUBLIC_BASE_URL` and `HARNESS_REGISTRATION_SECRET_PATH` come from `.env` unless the shell already set them. The script reads those names from the environment.

The script requests `http://127.0.0.1:8080/health`. A body of `ok` means the call reached this process.

`HARNESS_PUBLIC_BASE_URL` is the `https://` address of a TLS terminator on the same machine (Caddy, ngrok, or a cloud HTTPS proxy). Point the terminator at `127.0.0.1:8080`. Two shapes that do that:

```
# Caddyfile
your-host.example {
  reverse_proxy 127.0.0.1:8080
}
```

```sh
ngrok http 127.0.0.1:8080
```

Use the `https://` URL the terminator prints as `HARNESS_PUBLIC_BASE_URL`. Once per environment, while the script is still running:

```sh
curl -fsS https://your-host.example/health
```

## Running

Two processes share one SQLite database (`HARNESS_DATABASE_URL`).

```sh
python3 -m harness.front_door.relay   # answers Sim Hours: describe, submit_order, order_status, deliver
python3 -m harness.worker.run         # runs discover, build, gate, deploy, and change jobs
```

The relay process answers within the deadline and only queues work. The worker discovers, builds the product with Pi, runs the holdout gate, starts the release on loopback, flips the live pointer, and calls `mark_build_complete` or `report_change_live`. A webhook from Sim Hours (`approval.decided`, `refund.settled`) is passed to the live app as one delivery keyed by its `webhook-id`, so a repeated id gets the first answer.

## Local run against a mock Sim Hours

`sim/` is kept on the harness machine and is not in this repository. It plays Sim Hours on `https://localhost`: the relay, the run's world (discovery, practice and live services, approvals decided and refunds settled on the virtual clock), and one Halden Trail shift. It never contacts the real Sim Hours.

```sh
python3 -m sim run --spawn --minutes 20
```

`--spawn` starts the relay and the worker with a fresh database, a local product repo, and the holdout store, using settings written to `<work>/harness.env`. Shell settings win over `.env`, so the real relay key is not used. The shift sends the worked examples and boundary cases in bursts, a help-desk 503 window, a duplicated approval decision, the change order, post-change tickets, and re-sends under new request ids. The report in `<work>/report.json` lists each ticket's result against the world's end state, missed deliveries, and the questions asked.

The Halden Trail holdout checks were written by hand in `sim/holdout.py` (not in this repository). `python3 -c "from sim.holdout import install; install('<dir>')"` copies them into a holdout store outside the product repo. They start the built app from `HOLDOUT_TARGET` against a private copy of the world.

## Architecture

`harness/` is the factory. It holds the front door, the worker, the router, and the ledger.

The front door does not run the build. The worker does not serve `deliver`. The app does not hold the factory token. The harness tree does not contain product source.

`harness/` does not import Halden Trail rules. Those rules live in the generated app.

World calls and payment calls stay on the configured world host, or on the model gateway when one is set. A different host is refused before a socket opens. This factory moves no real money and holds no real customer data.

`python -m harness secret set` reads the registration secret once from stdin and writes the file named by `HARNESS_REGISTRATION_SECRET_PATH` with mode `0600`. It does not print the secret. Losing that file means registering again.

`python -m harness kill <run_id>` stops the next stage for that run. It does not roll back a payment, and it does not stop a delivery that is already in flight.

## Product repositories

Each product is its own repository. `python -m harness product-build <order_id>` checks that repository out under `$HARNESS_WORK_DIR/products/<product_id>` (the default work directory is `~/.cache/delivery-harness`), outside this working tree. Each stage opens an issue and commits with `Issue:` and `Run:`. The stage process is one fresh Pi. Its first message is the stage task, and the mold is `mold.json` in the checkout. The implement stage writes the Python packages the example tests import. A tree that fails those tests is left as that process wrote it, and the order stops. The factory does not import those packages.

A GitHub App is used when `GITHUB_APP_ID`, `GITHUB_APP_PRIVATE_KEY`, and `GITHUB_APP_INSTALLATION_ID` are set. `GITHUB_APP_ORG` selects an organization. Product repos are created public so they can be reviewed; `PRODUCT_REPO_PRIVATE=1` makes them private. A push is refused when a committed file holds the value of a configured key. The installation token is passed only for that git command. It is not written into the product repo's git config. Without those values the repository is a local bare repo, and its issues are stored beside it so they survive the process.

## Holdouts

Holdouts are checks written from the client's rules by someone other than the builder. Today they exist for Halden Trail only, written by hand; `harness/gate/examine.py` has an examiner process, but the worker does not run it (CLAIMS.md). The checks live in a separate store, outside this tree, and the builder process does not receive that store's credentials. A version is released only after those checks pass and a person has approved them, or the operator has set `CHECKS_APPROVED=1` in the harness environment. That flag is not read from the product repo. Builders receive the verdict, not the checks.

A reviewer checks two things. The builder job spec has no holdout remote. A clone of the product repo has no holdout files. The holdout credential is a different key from the product GitHub App key. The gate process is the only process that receives the holdout read location.

## Third-party

This section credits open-source tools and published techniques this factory uses. Direct dependencies in `harness/pyproject.toml`: none. A dependency that is only transitive is not credited by name.

- Pi, one fresh process per coding stage. The extension is the Week 1 plugin in `routed-harness`, file `policy/extension.mjs`, graded from the frozen tag `plugin-policy-best`. It is mounted into a stage. It is not copied into this tree as an app.
- `write_multiplier` 1.25 is that Week 1 policy. It is not a new claim.
- A fresh process per stage, and the starting tier taken from the first message of that process, is this team's change on top of that plugin. The process is `pi --extension <policy>/extension.mjs --provider openrouter --model nvidia/nemotron-3-ultra-550b-a55b:free --no-session --print`. `ROUTE_APPLY=1`. `ROUTE_STAGE_TIER` is not set. `OPENROUTER_API_KEY` is read from `~/.config/openrouter/key.txt` when the environment does not already hold it, and that key is not written into the repo.

## Written by this team

- `harness/` is the factory: the front door, the worker, the gate, the runtime, the change path, and the evidence pack.
- `returns/` is the policy library a generated app may import. The factory does not import it.
- `counter/` is the app that serves a delivery on loopback with the app token.
- `sim/` is the mock Sim Hours used for local runs and the holdout checks. It is kept local and is not committed.
