# Verified Delivery Harness

Git commit and branch rules: [CONTRIBUTING.md](CONTRIBUTING.md).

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

## Architecture

`harness/` is the factory. It holds the front door, the worker, the router, and the ledger.

The front door does not run the build. The worker does not serve `deliver`. The app does not hold the factory token. The harness tree does not contain product source.

`harness/` does not import Halden Trail rules. Those rules live in the generated app.

World calls and payment calls stay on the configured world host, or on the model gateway when one is set. A different host is refused before a socket opens. This factory moves no real money and holds no real customer data.

`python -m harness secret set` reads the registration secret once from stdin and writes the file named by `HARNESS_REGISTRATION_SECRET_PATH` with mode `0600`. It does not print the secret. Losing that file means registering again.

`python -m harness kill <run_id>` stops the next stage for that run. It does not roll back a payment, and it does not stop a delivery that is already in flight.

## Product repositories

Each product is its own repository. A stage or a deploy checks that repository out under `$WORK_DIR/products/<product_id>/<sha>`, outside this working tree, and deletes the checkout after the process or image is up.

## Holdouts

Holdouts are the checks an examiner writes from the client's rules. The examiner is not the builder. The checks live in a separate store, outside this tree, and the builder process does not receive that store's credentials. A version is released only after those checks pass and a person has approved them, or the operator has set `CHECKS_APPROVED=1` in the harness environment. That flag is not read from the product repo. Builders receive the verdict, not the checks.

A reviewer checks two things. The builder job spec has no holdout remote. A clone of the product repo has no holdout files. The holdout credential is a different key from the product GitHub App key. The gate process is the only process that receives the holdout read location.

## Third-party

This section credits open-source tools and published techniques this factory uses. Direct dependencies in `harness/pyproject.toml`: none. A dependency that is only transitive is not credited by name.

- Pi, one fresh process per coding stage. The extension is the Week 1 plugin in `routed-harness`, file `policy/extension.mjs`, graded from the frozen tag `plugin-policy-best`. It is mounted into a stage. It is not copied into this tree as an app.
- `write_multiplier` 1.25 is that Week 1 policy. It is not a new claim.
- A fresh process per stage, and the starting tier taken from the first message of that process, is this team's change on top of that plugin.

## Written by this team

- `harness/` is the factory: the front door, the worker, the gate, the runtime, the change path, and the evidence pack.
- `returns/` is the policy library a generated app may import. The factory does not import it.
- `counter/` is the app that serves a delivery on loopback with the app token.
