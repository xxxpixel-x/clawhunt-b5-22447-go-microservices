# Rights, Licensing, Data Hygiene & Provenance Statement

**Benchmark Task**: `FieldOps Hub` — B5 Cross-Platform Adaptation (Go Microservices · Expert · Problem #22447)  
**Authoring Status**: 100% Original Creation

---

## 1. Originality Statement

All source code, microservice architectures, synthetic seed datasets, responsive frontend assets, CLI tools, Dockerfiles, task instructions, reference patches, black-box verification suites, and audit scripts in this repository were **authored 100% from scratch** specifically for this benchmark task.

- No proprietary code, third-party benchmark tasks, private company repositories, or copied open-source applications were derived from or incorporated.
- All business domain entities (`FieldOps Hub`, hubs `north-grid` / `south-port` / `east-valley` / `west-ridge`, spare-parts `PART-001`..`PART-040`, work orders `WO-1001`..`WO-1048`, technician identifiers `Tech-Alex-01`..`Tech-Rina-08`, asset tags, and synthetic SHA-256 diagnostic strings) are **100% fictional and synthetically generated**.

---

## 2. Software Bill of Materials & SPDX License Inventory

This Go microservice platform uses **zero external Go module dependencies** (`workspace/go.mod` contains strictly `module fieldops-platform` and `go 1.22`).

| Component / Tool | Role | Version / Scope | SPDX License Identifier | Notes |
| :--- | :--- | :--- | :--- | :--- |
| `FieldOps Hub` Benchmark Repository (all files herein) | Task workspace, seed data, docs, solution patch, verifier, audit scripts | v1.0.0 | `MIT` | 100% original creation |
| Go Standard Library (`net/http`, `compress/gzip`, `encoding/json`, `sync`, `os`, etc.) | Runtime & build toolchain (`go 1.22`) | Go 1.22+ | `BSD-3-Clause` | Official Go toolchain; zero third-party Go modules |
| `golang:1.22-bookworm` Base Image | Offline container runtime environment | Debian 12 (Bookworm) / Go 1.22.12 | `BSD-3-Clause` / Debian DFSG | Official Docker Library Go image |
| Python 3 Standard Library | Headless black-box API, concurrency, durability & performance verifier (`verifier/test_api_and_perf.py`) | Python 3.11+ | `PSF-2.0` | Zero third-party Python packages required inside container |
| Playwright + Headless Chromium (Host Test Runner) | Cross-device viewport & offline E2E browser verification (`verifier/test_playwright_ui.py`) | Host verification tool only | `Apache-2.0` / `BSD-3-Clause` | Dev/test harness dependency; not bundled into workspace app |

---

## 3. Data Privacy, Security & Zero-PII Attestation

We explicitly certify that this repository contains:
- **Zero real production data** — all work orders, spare-parts quantities, telemetry metrics, and audit events are deterministically generated synthetic records.
- **Zero Personally Identifiable Information (PII)** — no real person names, personal email addresses, phone numbers, physical street addresses, national IDs, or real company records exist anywhere in the codebase or seed datasets.
- **Zero secrets, credentials, or API keys** — no tokens, private keys, passwords, `.env` secrets, or internal infrastructure endpoints are present.
- **Zero opaque binaries** — all deliverables are inspectable plain-text source, JSON, Markdown, shell, and Dockerfile assets.

---

## 4. License & Explicit AI Training / Evaluation / Modification Grant

### MIT License

Copyright (c) 2026 FieldOps Hub Benchmark Contributors

Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

### Explicit Grant for AI Model Training, Evaluation, Benchmarking & Derivative Modification

In addition to and consistent with the MIT License above, the authors hereby grant a **perpetual, worldwide, non-exclusive, royalty-free, irrevocable license** to:
1. **Use, copy, and process** all files in this repository (including task specifications, initial workspace code, seed data, reference patches, and verification suites) for **AI/ML model training, pre-training, post-training, fine-tuning, reinforcement learning, and synthetic data generation**;
2. **Execute, reproduce, and host** this benchmark task for **automated and human AI evaluation, leaderboard scoring, and capability auditing**;
3. **Modify, translate, adapt, refactor, and create derivative benchmark tasks** or test suites for research, internal, or commercial evaluation pipelines without additional royalties or attribution restrictions beyond the MIT copyright notice.
