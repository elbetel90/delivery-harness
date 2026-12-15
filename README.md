# Verified Delivery Harness

Git commit and branch rules: [CONTRIBUTING.md](CONTRIBUTING.md).

## Reachability

Register with Relay. The harness connects out to Sim Hours. No public hostname is required.

```sh
export SIMHOURS_RELAY_KEY=shown-once-key
export HARNESS_RELAY_URL=https://simhours.example/api/mcp/relay
python3 -m harness.front_door.relay
```

The client reads the key from the environment and does not log it.

A separate process can listen on HTTP at `127.0.0.1`. It does not terminate TLS. `GET /health` returns `ok` when that process is up. Product app ports bind to loopback as well.

```sh
export HARNESS_PUBLIC_BASE_URL=https://your-host.example
export HARNESS_REGISTRATION_SECRET_PATH=/path/to/secret
./scripts/https-reach.sh 8080
```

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

## Product repositories

Each product is its own repository. A stage or a deploy checks that repository out under `$WORK_DIR/products/<product_id>/<sha>`, outside this working tree, and deletes the checkout after the process or image is up.

## Holdouts

Holdouts are the checks an examiner writes from the client's rules. The examiner is not the builder. The checks live in a separate store, outside this tree, and the builder process does not receive that store's credentials. A version is released only after those checks pass. Builders receive the verdict, not the checks.

## Third-party

This section credits open-source tools and published techniques this factory uses. The Week 1 plugin from `routed-harness` (`policy/extension.mjs`) is mounted into a coding stage. It is not copied into this tree as an app.

## Ours

This section names the parts written by this team, separate from the tools credited above.
