# FieldOps Hub — B5 Cross-Platform Adaptation Benchmark (Go Microservices · Expert · #22447)

A 100% original, offline-reproducible expert benchmark task evaluating cross-platform adaptation across a **multi-service Go 1.22 platform** (`inventory-svc`, `order-svc`, `gateway-bff`, `wo-cli`) and a **vanilla responsive Web UI**.

## Repository Structure

```text
.
├── instruction.md             # Bilingual (EN/ZH) task specification (zero test leakage)
├── task.yaml                  # Structured benchmark metadata & SLA targets
├── RIGHTS_AND_PROVENANCE.md   # Originality, SPDX inventory, MIT + AI training/eval grant, zero PII
├── environment/
│   ├── Dockerfile             # Offline golang:1.22-bookworm container image
│   └── docker-compose.yml     # 3-container microservice deployment topology
├── workspace/                 # Initial baseline (desktop works; cross-platform gaps intact)
│   ├── go.mod                 # Pure Go 1.22 stdlib (0 external dependencies)
│   ├── cmd/                   # inventory-svc, order-svc, gateway-bff, wo-cli
│   ├── internal/              # domain, store, inventory, order, bff
│   ├── data/                  # 40 synthetic SKUs + 48 synthetic work orders
│   ├── web/                   # Desktop-first web UI (index.html, styles.css, app.js)
│   ├── scripts/               # start_all.sh & stop_all.sh
│   └── tests/                 # desktop_regression_test.go
├── solution/
│   ├── solution.patch         # Unified diff transforming workspace/ -> full cross-platform solution
│   └── solve.sh               # Applies solution.patch cleanly (supports both patch & git apply)
├── verifier/
│   ├── verify.sh              # Unified black-box verifier entrypoint (returns reward 0/1)
│   ├── test_api_and_perf.py   # Stdlib-only API, -race, concurrency, durability, CLI & P95 verifier
│   └── test_playwright_ui.py  # Real Headless Chromium E2E (1440/768/375 + offline replay + anti-cheat)
├── scripts/
│   ├── run_negative_and_alt_audit.py  # Validates baseline, reference, alternative valid impl, and 7 cheats
│   └── scan_provenance_hygiene.py     # Static PII / credential / binary / license hygiene scanner
└── reports/                   # Executed verification & audit evidence
```

## Quickstart (Local)

```bash
# 1. Verify baseline desktop regression passes
(cd workspace && go test -race -v ./...)

# 2. Start all 3 Go services locally (http://127.0.0.1:18080)
./workspace/scripts/start_all.sh
curl -s http://127.0.0.1:18080/api/v1/health
./workspace/scripts/stop_all.sh

# 3. Verify baseline fails the cross-platform verifier (reward=0)
./verifier/verify.sh --workspace ./workspace

# 4. Apply reference solution onto a clean copy and verify all checks pass (reward=1)
cp -a ./workspace /tmp/fieldops-ref
./solution/solve.sh /tmp/fieldops-ref
./verifier/verify.sh --workspace /tmp/fieldops-ref
```

## Quickstart (Offline Docker)

```bash
# Build 100% offline using cached golang:1.22-bookworm
docker build --no-cache --network=none -t fieldops-b5-22447 -f environment/Dockerfile .

# Run containerized services & verify baseline vs reference inside --network=none
docker run --rm --network=none fieldops-b5-22447 \
  /bin/bash -c "cd /app/workspace && go test -race ./..."

docker run --rm --network=none fieldops-b5-22447 \
  /bin/bash -c "cp -a /app/workspace /tmp/ws && /app/solution/solve.sh /tmp/ws && /app/verifier/verify.sh --skip-ui --workspace /tmp/ws"
```
