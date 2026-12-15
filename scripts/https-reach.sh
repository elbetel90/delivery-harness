#!/bin/sh
# Start the front door on loopback HTTP and probe /health.
# A TLS terminator (Caddy, ngrok, or a cloud HTTPS proxy) publishes the https URL.
# Usage: ./scripts/https-reach.sh <filler-port>
# SMOKE_ONCE=1 curls the local health route and exits.

set -eu

if [ "${1:-}" = "" ]; then
  echo "usage: ./scripts/https-reach.sh <filler-port>" >&2
  exit 1
fi

ROOT=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
cd "$ROOT"
PORT=$1
export HARNESS_LISTEN_ADDRESS="127.0.0.1:${PORT}"
export PYTHONPATH="${ROOT}${PYTHONPATH:+:$PYTHONPATH}"

case "${HARNESS_PUBLIC_BASE_URL:-}" in
  https://*) ;;
  *)
    echo "Set HARNESS_PUBLIC_BASE_URL to the https address the terminator exposes." >&2
    exit 1
    ;;
esac

if [ "${HARNESS_REGISTRATION_SECRET_PATH:-}" = "" ]; then
  echo "Set HARNESS_REGISTRATION_SECRET_PATH to the registration secret file." >&2
  exit 1
fi

python3 -m harness.front_door.serve &
PID=$!
cleanup() {
  kill "$PID" 2>/dev/null || true
  wait "$PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

ok=0
i=0
while [ "$i" -lt 50 ]; do
  if curl -fsS "http://127.0.0.1:${PORT}/health"; then
    ok=1
    break
  fi
  i=$((i + 1))
  sleep 0.1
done
echo

if [ "$ok" -ne 1 ]; then
  echo "local health check did not reach the process" >&2
  exit 1
fi

PUBLIC=${HARNESS_PUBLIC_BASE_URL%/}
echo "Process is up on http://127.0.0.1:${PORT}/health"
echo "Registered address: ${HARNESS_PUBLIC_BASE_URL}"
echo "Point the TLS terminator at 127.0.0.1:${PORT}."
echo "Once per environment: curl -fsS ${PUBLIC}/health"

if [ "${SMOKE_ONCE:-}" = "1" ]; then
  exit 0
fi

wait "$PID"
