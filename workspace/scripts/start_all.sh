#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export PATH="/usr/local/go/bin:/go/bin:$PATH"

export INVENTORY_PORT="${INVENTORY_PORT:-18081}"
export ORDER_PORT="${ORDER_PORT:-18082}"
export GATEWAY_PORT="${GATEWAY_PORT:-18080}"
export DATA_DIR="${DATA_DIR:-$ROOT_DIR/var/data}"
export RUN_DIR="${RUN_DIR:-$ROOT_DIR/var/run}"
export BIN_DIR="${BIN_DIR:-$ROOT_DIR/var/bin}"
export WEB_DIR="${WEB_DIR:-$ROOT_DIR/web}"
export SEED_INVENTORY_FILE="${SEED_INVENTORY_FILE:-$ROOT_DIR/data/seed_inventory.json}"
export SEED_WORKORDERS_FILE="${SEED_WORKORDERS_FILE:-$ROOT_DIR/data/seed_workorders.json}"
export INVENTORY_URL="http://127.0.0.1:${INVENTORY_PORT}"
export ORDER_URL="http://127.0.0.1:${ORDER_PORT}"

mkdir -p "$DATA_DIR" "$RUN_DIR" "$BIN_DIR"

cd "$ROOT_DIR"
go build -buildvcs=false -o "$BIN_DIR/inventory-svc" ./cmd/inventory-svc
go build -buildvcs=false -o "$BIN_DIR/order-svc" ./cmd/order-svc
go build -buildvcs=false -o "$BIN_DIR/gateway-bff" ./cmd/gateway-bff
go build -buildvcs=false -o "$BIN_DIR/wo-cli" ./cmd/wo-cli

wait_for_health() {
  local url="$1"
  local name="$2"
  for _ in $(seq 1 60); do
    if curl -fsS "$url" >/dev/null 2>&1; then
      return 0
    fi
    sleep 0.15
  done
  echo "ERROR: $name did not become healthy at $url" >&2
  return 1
}

"$BIN_DIR/inventory-svc" </dev/null >"$RUN_DIR/inventory-svc.log" 2>&1 &
echo $! >"$RUN_DIR/inventory-svc.pid"
wait_for_health "http://127.0.0.1:${INVENTORY_PORT}/healthz" "inventory-svc"

"$BIN_DIR/order-svc" </dev/null >"$RUN_DIR/order-svc.log" 2>&1 &
echo $! >"$RUN_DIR/order-svc.pid"
wait_for_health "http://127.0.0.1:${ORDER_PORT}/healthz" "order-svc"

"$BIN_DIR/gateway-bff" </dev/null >"$RUN_DIR/gateway-bff.log" 2>&1 &
echo $! >"$RUN_DIR/gateway-bff.pid"
wait_for_health "http://127.0.0.1:${GATEWAY_PORT}/api/v1/health" "gateway-bff"

echo "FieldOps Hub started: gateway=http://127.0.0.1:${GATEWAY_PORT} order=:${ORDER_PORT} inventory=:${INVENTORY_PORT}"
