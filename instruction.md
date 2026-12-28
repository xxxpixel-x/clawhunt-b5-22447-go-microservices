# FieldOps Hub — Cross-Platform Adaptation for Go Microservices
# FieldOps Hub — Go 微服务跨端适配任务说明书

> **Task ID**: `22447` (`B5-Go-Microservices-Cross-Platform-Expert`)  
> **Domain**: Field Work-Order & Spare-Parts Inventory Collaboration Platform (`FieldOps Hub`)  
> **Runtime**: Pure Go 1.22+ Standard Library (zero external Go module dependencies) + Vanilla ES Modules Web UI

---

## 1. Background & Problem Statement / 背景与任务目标

**English**:  
`FieldOps Hub` is a multi-service Go platform (`inventory-svc`, `order-svc`, `gateway-bff`, and `wo-cli`) used by industrial maintenance teams across four synthetic regional hubs (`north-grid`, `south-port`, `east-valley`, `west-ridge`) to manage maintenance work orders and spare-parts reservations.

Currently, the platform was built strictly for high-bandwidth desktop browsers (`1440×900`):
- `gateway-bff` proxies full, uncompressed desktop work-order payloads (containing long diagnostic descriptions, equipment metadata, audit trails, attachments, and part lists) to every caller regardless of client capabilities.
- Mobile technicians working on constrained connections and intermittent underground connectivity cannot perform incremental delta synchronization or queue work orders / status updates offline for safe idempotent replay.
- `wo-cli` only supports basic listing against the full desktop endpoint and lacks compact CLI streaming, cursor sync, and batch replay commands.
- The Web UI (`web/`) enforces fixed desktop widths (`min-width: 1280px` / `1120px`) with a permanent `260px` sidebar, causing severe horizontal overflow and unusable touch controls on tablet (`768×1024`) and mobile (`375×812`) viewports.

Your task is to adapt `FieldOps Hub` across **Desktop Web**, **Mobile Low-Bandwidth Web**, and **CLI** clients **without breaking any existing desktop API semantics, inventory integrity, or regression tests**.

**中文**：  
`FieldOps Hub` 是一个面向工业运维协同场景的多服务 Go 平台（包含 `inventory-svc`、`order-svc`、`gateway-bff` 与 `wo-cli`），管理 4 个区域站点（`north-grid`、`south-port`、`east-valley`、`west-ridge`）的工单流转与备件库存预留。当前版本仅面向高带宽桌面浏览器设计，存在以下跨端短板：无客户端能力协商与载荷裁剪压缩、无单调游标增量同步、无离线幂等重放批次接口、CLI 缺少增量同步与重放能力、Web 端采用固定桌面宽度布局且无离线队列能力。

你的目标是在**严格兼容既有桌面端 API 与回归测试**的前提下，完成全链路跨端适配（桌面 Web / 移动低带宽 Web / CLI 终端）。

---

## 2. Existing Workspace Architecture / 初始工程结构

```text
workspace/
  go.mod                        # Pure Go 1.22 module (keep zero external deps)
  cmd/
    inventory-svc/main.go       # Spare-parts inventory service (default :18081)
    order-svc/main.go           # Work-order lifecycle service (default :18082)
    gateway-bff/main.go         # API Gateway / BFF + static Web UI server (default :18080)
    wo-cli/main.go              # Field technician CLI client
  internal/
    domain/models.go            # Shared domain schemas and validators
    store/jsonstore.go          # Atomic JSON snapshot + append-only JSONL WAL persistence
    inventory/{service,http}.go # Durable inventory + atomic idempotent reservations
    order/{service,http}.go     # Durable work orders with monotonic seq and per-order version
    bff/gateway.go              # Gateway BFF handlers + static file serving
  data/
    seed_inventory.json         # 40 synthetic spare-part SKUs (PART-001 .. PART-040)
    seed_workorders.json        # 48 synthetic work orders (WO-1001 .. WO-1048)
  web/
    index.html                  # Web client markup
    styles.css                  # Web client stylesheet
    app.js                      # Vanilla ES module client logic
  scripts/
    start_all.sh                # Build and start all 3 Go services with health checks
    stop_all.sh                 # Gracefully stop all 3 Go services
  tests/
    desktop_regression_test.go  # Existing desktop regression suite (MUST KEEP PASSING)
```

### Quickstart Commands / 本地启动与回归命令

```bash
# Run existing Go regression tests with race detector
cd workspace && go test -race -v ./...

# Start all 3 microservices locally (ports configurable via env vars)
./workspace/scripts/start_all.sh

# Stop all 3 microservices cleanly
./workspace/scripts/stop_all.sh
```

---

## 3. Functional & Cross-Platform Requirements / 功能与跨端适配契约

> **Hard Constraint / 兼容性红线**:  
> Do NOT add third-party Go modules to `go.mod` (environment runs offline with pure Go 1.22 stdlib). Do NOT break existing desktop APIs or `tests/desktop_regression_test.go`. Do NOT weaken persistence across restarts.

### 3.1 Desktop Backward Compatibility / 桌面端向后兼容
- `GET /api/v1/workorders` without a profile hint OR with `X-Client-Profile: desktop` MUST continue returning full desktop work-order records containing all existing fields:
  `id`, `code`, `title`, `status`, `priority`, `hub`, `assignee`, `description`, `equipment_meta`, `audit_trail`, `attachments`, `parts_list`, `version`, `seq`, `updated_at`.
- Existing filters (`?hub=`, `?status=`, `?priority=`, `?limit=`, `?offset=`), single-order lookup (`GET /api/v1/workorders/{id}`), creation (`POST /api/v1/workorders`), status transition (`PATCH /api/v1/workorders/{id}/status`), notes (`POST /api/v1/workorders/{id}/notes`), and inventory listing (`GET /api/v1/inventory`) MUST preserve their existing behavior.
- All tests in `tests/desktop_regression_test.go` MUST continue passing under `go test -race ./...`.

### 3.2 Client Capability Negotiation, Field Projection & Gzip / 客户端能力协商、字段裁剪与压缩
1. **Profile Resolution Precedence** (case-insensitive, valid values: `desktop`, `mobile`, `cli`):
   1. `?profile=` query parameter (highest priority)
   2. `X-Client-Profile` HTTP request header
   3. `User-Agent` mobile heuristic (contains `Mobile`, `Android`, or `iPhone`, case-insensitive → resolves to `mobile`)
   4. Default fallback → `desktop`
   - If an explicit `?profile=` or `X-Client-Profile` value is outside `{desktop, mobile, cli}`, return HTTP `400 Bad Request` with a JSON error object.
2. **Response Headers**:
   - All `/api/v1/*` responses MUST emit:
     - `X-Resolved-Profile: <desktop|mobile|cli>`
     - `Vary` header containing both `X-Client-Profile` and `Accept-Encoding`.
3. **Gzip Transport Compression**:
   - When the client sends `Accept-Encoding` containing `gzip` (and not `gzip;q=0`), compress JSON/NDJSON responses using `gzip` and emit `Content-Encoding: gzip`.
4. **Mobile Slim Projection (`mobile` profile on `GET /api/v1/workorders`)**:
   - Each item in `items` MUST include:
     `id`, `code`, `title`, `status`, `priority`, `hub`, `assignee`, `parts_count` (integer), `version`, `seq`, `updated_at`, and `summary` (string, `<= 120` characters derived from `description`).
   - Each item MUST OMIT heavy desktop-only fields:
     `description`, `audit_trail`, `attachments`, `equipment_meta`, `parts_list`.
   - **Payload Budget SLA** (for the 48 seeded work orders):
     - Uncompressed mobile JSON size MUST be **`<= 40%`** of the uncompressed desktop JSON size.
     - Gzipped mobile wire response size MUST be **`<= 12288` bytes (12 KB)**.
5. **CLI Compact Profile (`cli` profile on `GET /api/v1/workorders`)**:
   - Each item MUST include compact fields: `id`, `code`, `status`, `priority`, `hub`, `version`, `seq`, `title` (and omit heavy desktop-only fields `description`, `audit_trail`, `attachments`, `equipment_meta`, `parts_list`).
   - When `?format=ndjson` is supplied under the `cli` profile, respond with `Content-Type: application/x-ndjson` and newline-delimited JSON objects (one compact work order per line).

### 3.3 Monotonic Cursor Delta Sync / 单调游标增量同步
Implement `GET /api/v1/sync/workorders` (backed by `order-svc`):
- **Query Parameters**:
  - `cursor`: non-negative 64-bit integer (default `0`). Negative or non-integer values MUST return HTTP `400`.
  - `limit`: integer in `[1, 100]` (default `20`). Out-of-range or non-integer values MUST return HTTP `400`.
  - Optional `profile` (follows the same client profile negotiation rules).
- **Response Schema** (`200 OK`):
  ```json
  {
    "profile": "mobile",
    "cursor": 0,
    "next_cursor": 20,
    "server_seq": 48,
    "has_more": true,
    "changes": [ ... ]
  }
  ```
- **Semantics**:
  - `changes` contains ONLY work orders with `seq > cursor`, strictly sorted by `seq ASC`, bounded by `limit`, and projected according to the resolved profile (`desktop` full / `mobile` slim / `cli` compact).
  - `next_cursor` equals the `seq` of the last element in `changes` (or equals `cursor` when `changes` is empty).
  - `server_seq` is strictly monotonic across all creates/updates/notes AND survives full service restarts.
  - Emits `X-Resolved-Profile`, `Vary`, and supports `Accept-Encoding: gzip`.

### 3.4 Offline Idempotent Replay Batch / 离线操作幂等重放批次
Implement `POST /api/v1/offline/replay` (backed by `order-svc` + `inventory-svc`):
- **Request Schema**:
  ```json
  {
    "client_id": "mobile-client-01",
    "operations": [
      {
        "op_id": "unique-op-id-1",
        "type": "create_order | update_status | add_note",
        "workorder_id": "optional-target-id",
        "expected_version": 1,
        "payload": { ... }
      }
    ]
  }
  ```
  - Missing `client_id`, empty `operations`, missing `op_id`, invalid `type`, or malformed JSON MUST return HTTP `400`.
- **Response Schema** (`200 OK`):
  ```json
  {
    "client_id": "mobile-client-01",
    "processed": 2,
    "results": [
      {
        "op_id": "unique-op-id-1",
        "status": "applied | duplicate | conflict | rejected",
        "workorder_id": "wo-1049",
        "version": 1,
        "seq": 49,
        "server_version": 0,
        "error": ""
      }
    ]
  }
  ```
- **Durability, Idempotency & Concurrency Guarantees**:
  1. **Exact Idempotency**: Replaying an already-applied `op_id` — whether sequentially, in the same batch, **concurrently across parallel requests**, OR **after full service restart** — MUST return `"status": "duplicate"` with the original `workorder_id` and `version`, MUST NOT create a duplicate work order, and MUST NOT double-deduct inventory stock.
  2. **Optimistic Concurrency Conflict Detection**: For `update_status` and `add_note`, when `expected_version > 0` and `expected_version != current_version`, return `"status": "conflict"` and `"server_version": <current_version>`, leave the work order unmodified, and continue executing subsequent valid operations in the same batch.
  3. **Atomic Inventory Coupling**: `create_order` with `parts_list` MUST reserve inventory via `inventory-svc` using `op_id` as the `Idempotency-Key`. Insufficient stock or invalid SKU MUST return `"status": "rejected"` without creating a phantom work order or mutating inventory.

### 3.5 CLI Adaptation (`cmd/wo-cli`) / CLI 客户端适配
Update `cmd/wo-cli/main.go` to support:
- `wo-cli list --gateway <url> [--ndjson]`: sends `X-Client-Profile: cli` and prints compact single-line records (or raw NDJSON when `--ndjson` is passed).
- `wo-cli sync --gateway <url> --cursor <n> [--limit <m>]`: sends `X-Client-Profile: cli` to `/api/v1/sync/workorders` and prints the JSON response to stdout.
- `wo-cli replay --gateway <url> --file <path>`: reads a replay batch JSON file, sends it to `POST /api/v1/offline/replay` with `X-Client-Profile: cli`, and prints the JSON response to stdout.

### 3.6 Responsive Cross-Device Web UI & Offline Replay (`web/`) / 响应式多端界面与离线重放
Adapt `web/index.html`, `web/styles.css`, and `web/app.js` (vanilla HTML/CSS/ES modules, zero npm build step):
1. **Desktop (`1440×900`)**: Preserve all existing desktop workflows (table view, filters, Create Work Order, Advance Status, Details, Inventory panel) with zero console errors and zero horizontal overflow.
2. **Tablet (`768×1024`) & Mobile (`375×812`)**:
   - Eliminate fixed desktop width overflow (`document.documentElement.scrollWidth <= window.innerWidth + 1`).
   - Every visible work-order row/card and its primary interactive buttons MUST remain fully within the viewport (`rect.left >= 0`, `rect.right <= window.innerWidth + 1`, `rect.width > 0`) — do NOT mask wide tables with `overflow-x: hidden` clipping!
   - On narrow mobile viewports (`<= 767px`), render a mobile-friendly card/list layout with responsive filter/drawer navigation, negotiate `X-Client-Profile: mobile` when fetching `/api/v1/workorders`, and size primary interactive buttons for touch (`height >= 40px`).
3. **Offline Queue & Replay Workflow**:
   - Provide an accessible visible offline sync status indicator (displaying the pending count, e.g. `Pending Sync: 0`) and a visible Sync trigger button (e.g. `Sync Offline Queue`).
   - When the browser is offline (or network requests fail), creating a work order or updating status MUST queue the operation in `localStorage`, increment the visible pending counter, and keep the queued state visible.
   - Upon reconnecting (`online` event and/or clicking the Sync button), the client MUST submit queued operations to `POST /api/v1/offline/replay`, clear applied/duplicate operations from `localStorage` so pending count returns to `0`, and reload persisted work orders and inventory from the backend.
4. **Accessible Semantic Controls**:
   - Keep semantic roles/labels on core controls so users and assistive technologies can interact reliably: Create button (`New Work Order` / `Create Work Order`), labeled form fields (`Title`, `Hub`, `Priority`, `Description`), submit button (`Create Order`), inventory toggle (`Inventory`), work-order status action (`Advance Status` / `Update Status`), pending count indicator (`role="status"` containing `Pending Sync: N`), and Sync button (`Sync`).

### 3.7 Concurrency & Performance SLA / 并发与性能指标
- `go test -race ./...` MUST pass with zero data races.
- Under 100 concurrent mixed-profile requests (`desktop` + `mobile` gzip + `cli` + `sync`), the gateway MUST achieve **0 errors** and **`P95 < 100ms`** locally / in-container.
