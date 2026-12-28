#!/usr/bin/env python3
"""
Independent Black-Box API, Concurrency, Durability, CLI & Performance Verifier
for FieldOps Hub (Problem #22447).

Uses Python 3 standard library ONLY so it runs cleanly in both offline
golang:1.22-bookworm containers and host pytest environments.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import gzip
import http.client
import json
import os
import shutil
import signal
import socket
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.parse
from pathlib import Path
from typing import Any


REQUIRED_DESKTOP_FIELDS = {
    "id",
    "code",
    "title",
    "status",
    "priority",
    "hub",
    "assignee",
    "description",
    "equipment_meta",
    "audit_trail",
    "attachments",
    "parts_list",
    "version",
    "seq",
    "updated_at",
}

REQUIRED_MOBILE_FIELDS = {
    "id",
    "code",
    "title",
    "status",
    "priority",
    "hub",
    "assignee",
    "parts_count",
    "version",
    "seq",
    "updated_at",
    "summary",
}

DISALLOWED_SLIM_FIELDS = {
    "description",
    "audit_trail",
    "attachments",
    "equipment_meta",
    "parts_list",
}

REQUIRED_CLI_FIELDS = {
    "id",
    "code",
    "status",
    "priority",
    "hub",
    "version",
    "seq",
    "title",
}


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def raw_http_request(
    port: int,
    method: str,
    path: str,
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
    timeout: float = 8.0,
) -> tuple[int, dict[str, str], bytes, float]:
    """Perform raw HTTP/1.1 call without transparent decompression so wire bytes are exact."""
    t0 = time.perf_counter()
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    hdrs = dict(headers or {})
    if body is not None and "Content-Type" not in hdrs:
        hdrs["Content-Type"] = "application/json"
    try:
        conn.request(method, path, body=body, headers=hdrs)
        resp = conn.getresponse()
        raw = resp.read()
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        # Combine multi-value headers (like Vary) properly
        resp_headers: dict[str, str] = {}
        for k, v in resp.getheaders():
            lk = k.lower()
            if lk in resp_headers:
                resp_headers[lk] = resp_headers[lk] + ", " + v
            else:
                resp_headers[lk] = v
        return resp.status, resp_headers, raw, elapsed_ms
    finally:
        conn.close()


def decode_json_body(headers: dict[str, str], raw: bytes) -> Any:
    data = raw
    if headers.get("content-encoding", "").lower() == "gzip":
        data = gzip.decompress(raw)
    return json.loads(data.decode("utf-8"))


def header_has_vary_tokens(headers: dict[str, str], required: set[str]) -> bool:
    vary = headers.get("vary", "")
    tokens = {t.strip().lower() for t in vary.split(",") if t.strip()}
    return required.issubset(tokens)


class ServiceCluster:
    def __init__(self, workspace: Path, tmp_root: Path):
        self.workspace = workspace
        self.tmp_root = tmp_root
        self.bin_dir = tmp_root / "bin"
        self.data_dir = tmp_root / "data"
        self.log_dir = tmp_root / "logs"
        self.bin_dir.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.log_dir.mkdir(parents=True, exist_ok=True)

        self.inv_port = find_free_port()
        self.ord_port = find_free_port()
        self.gw_port = find_free_port()
        self.procs: list[tuple[str, subprocess.Popen]] = []

    def build(self) -> None:
        env = os.environ.copy()
        env["PATH"] = f"/usr/local/go/bin:/go/bin:{env.get('PATH', '')}"
        for name, pkg in [
            ("inventory-svc", "./cmd/inventory-svc"),
            ("order-svc", "./cmd/order-svc"),
            ("gateway-bff", "./cmd/gateway-bff"),
            ("wo-cli", "./cmd/wo-cli"),
        ]:
            proc = subprocess.run(
                ["go", "build", "-buildvcs=false", "-o", str(self.bin_dir / name), pkg],
                cwd=str(self.workspace),
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
            )
            if proc.returncode != 0:
                raise RuntimeError(f"go build {pkg} failed:\n{proc.stdout}\n{proc.stderr}")

    def start(self) -> None:
        env = os.environ.copy()
        env.update(
            {
                "INVENTORY_PORT": str(self.inv_port),
                "ORDER_PORT": str(self.ord_port),
                "GATEWAY_PORT": str(self.gw_port),
                "DATA_DIR": str(self.data_dir),
                "WEB_DIR": str(self.workspace / "web"),
                "SEED_INVENTORY_FILE": str(self.workspace / "data" / "seed_inventory.json"),
                "SEED_WORKORDERS_FILE": str(self.workspace / "data" / "seed_workorders.json"),
                "INVENTORY_URL": f"http://127.0.0.1:{self.inv_port}",
                "ORDER_URL": f"http://127.0.0.1:{self.ord_port}",
            }
        )
        for name, port, health_path in [
            ("inventory-svc", self.inv_port, "/healthz"),
            ("order-svc", self.ord_port, "/healthz"),
            ("gateway-bff", self.gw_port, "/api/v1/health"),
        ]:
            log_file = open(self.log_dir / f"{name}.log", "ab")
            p = subprocess.Popen(
                [str(self.bin_dir / name)],
                cwd=str(self.workspace),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log_file,
                stderr=subprocess.STDOUT,
            )
            self.procs.append((name, p))
            self._wait_healthy(name, port, health_path)

    def _wait_healthy(self, name: str, port: int, path: str) -> None:
        deadline = time.time() + 12.0
        last_err = ""
        while time.time() < deadline:
            try:
                status, _, _, _ = raw_http_request(port, "GET", path, timeout=1.5)
                if status == 200:
                    return
                last_err = f"HTTP {status}"
            except Exception as e:
                last_err = str(e)
            time.sleep(0.1)
        raise RuntimeError(f"{name} failed health check at :{port}{path}: {last_err}")

    def stop(self) -> None:
        for _, p in reversed(self.procs):
            if p.poll() is None:
                try:
                    p.send_signal(signal.SIGTERM)
                except ProcessLookupError:
                    pass
        deadline = time.time() + 5.0
        for _, p in reversed(self.procs):
            remaining = max(0.1, deadline - time.time())
            try:
                p.wait(timeout=remaining)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait(timeout=2)
        self.procs.clear()


def run_verification(workspace_dir: Path) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    metrics: dict[str, Any] = {}

    def record(name: str, passed: bool, detail: str = "") -> None:
        checks.append({"name": name, "passed": bool(passed), "detail": detail})

    # 1. go test -race ./... (existing desktop regression + any Go tests)
    env = os.environ.copy()
    env["PATH"] = f"/usr/local/go/bin:/go/bin:{env.get('PATH', '')}"
    try:
        t0 = time.perf_counter()
        proc = subprocess.run(
            ["go", "test", "-race", "./..."],
            cwd=str(workspace_dir),
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )
        dur = round(time.perf_counter() - t0, 2)
        metrics["go_test_race_seconds"] = dur
        record(
            "go_test_race_desktop_regression",
            proc.returncode == 0,
            f"exit={proc.returncode} ({dur}s)" + ("" if proc.returncode == 0 else f": {proc.stdout}\n{proc.stderr}"),
        )
    except Exception as e:
        record("go_test_race_desktop_regression", False, str(e))

    tmp_root = Path(tempfile.mkdtemp(prefix="b5-22447-verify-"))
    cluster = ServiceCluster(workspace_dir, tmp_root)
    try:
        # 2. Build all binaries
        try:
            cluster.build()
            record("build_all_binaries", True, "Built inventory-svc, order-svc, gateway-bff, wo-cli")
        except Exception as e:
            record("build_all_binaries", False, str(e))
            return _finalize(checks, metrics)

        # 3. Start all 3 services and verify health
        try:
            cluster.start()
            st, hdrs, raw, _ = raw_http_request(cluster.gw_port, "GET", "/api/v1/health")
            health = decode_json_body(hdrs, raw)
            ok = (
                st == 200
                and health.get("status") == "ok"
                and health.get("dependencies", {}).get("order") == "ok"
                and health.get("dependencies", {}).get("inventory") == "ok"
            )
            record("service_startup_and_health", ok, f"status={st} body={health}")
            if not ok:
                return _finalize(checks, metrics)
        except Exception as e:
            record("service_startup_and_health", False, str(e))
            return _finalize(checks, metrics)

        # 4. Desktop backward compatibility
        desktop_raw_len = 0
        try:
            st, hdrs, raw, _ = raw_http_request(cluster.gw_port, "GET", "/api/v1/workorders")
            desktop_raw_len = len(raw)
            data = decode_json_body(hdrs, raw)
            items = data.get("items", [])
            missing_keys = []
            for it in items:
                diff = REQUIRED_DESKTOP_FIELDS - set(it.keys())
                if diff:
                    missing_keys.append((it.get("id"), sorted(diff)))
                    break
            vary_ok = header_has_vary_tokens(hdrs, {"x-client-profile", "accept-encoding"})
            resolved = hdrs.get("x-resolved-profile", "")

            # Also verify explicit desktop profile and filter query
            st_f, hdrs_f, raw_f, _ = raw_http_request(
                cluster.gw_port,
                "GET",
                "/api/v1/workorders?hub=north-grid&status=open",
                headers={"X-Client-Profile": "desktop"},
            )
            filtered = decode_json_body(hdrs_f, raw_f)
            filter_ok = (
                st_f == 200
                and len(filtered.get("items", [])) > 0
                and all(x.get("hub") == "north-grid" and x.get("status") == "open" for x in filtered["items"])
            )

            ok = (
                st == 200
                and len(items) == 48
                and desktop_raw_len >= 70000
                and not missing_keys
                and resolved == "desktop"
                and vary_ok
                and filter_ok
            )
            metrics["desktop_uncompressed_bytes"] = desktop_raw_len
            record(
                "desktop_backward_compatibility",
                ok,
                f"items={len(items)} bytes={desktop_raw_len} resolved={resolved!r} vary={hdrs.get('vary', '')!r} missing={missing_keys} filter_ok={filter_ok}",
            )
        except Exception as e:
            record("desktop_backward_compatibility", False, str(e))

        # 5. Profile negotiation precedence & invalid profile rejection
        try:
            mobile_ua = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_2 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148"
            cases = [
                ("default", "/api/v1/workorders", {}, 200, "desktop"),
                ("ua_mobile", "/api/v1/workorders", {"User-Agent": mobile_ua}, 200, "mobile"),
                ("hdr_overrides_ua", "/api/v1/workorders", {"User-Agent": mobile_ua, "X-Client-Profile": "cli"}, 200, "cli"),
                ("query_overrides_hdr_ua", "/api/v1/workorders?profile=desktop", {"User-Agent": mobile_ua, "X-Client-Profile": "mobile"}, 200, "desktop"),
                ("query_mobile_overrides_desktop", "/api/v1/workorders?profile=mobile", {"X-Client-Profile": "desktop"}, 200, "mobile"),
                ("invalid_query_profile", "/api/v1/workorders?profile=smartwatch", {}, 400, None),
                ("invalid_hdr_profile", "/api/v1/workorders", {"X-Client-Profile": "invalid-prof"}, 400, None),
            ]
            failures = []
            for label, path, hdr, exp_st, exp_prof in cases:
                st, rh, _, _ = raw_http_request(cluster.gw_port, "GET", path, headers=hdr)
                if st != exp_st:
                    failures.append(f"{label}: expected status {exp_st}, got {st}")
                elif exp_prof is not None and rh.get("x-resolved-profile") != exp_prof:
                    failures.append(f"{label}: expected profile {exp_prof}, got {rh.get('x-resolved-profile')!r}")
            record("profile_negotiation_precedence", not failures, "all 7 precedence/validation cases passed" if not failures else "; ".join(failures))
        except Exception as e:
            record("profile_negotiation_precedence", False, str(e))

        # 6. Mobile slim projection + gzip wire SLA
        try:
            st_raw, hdrs_raw, body_raw, _ = raw_http_request(
                cluster.gw_port, "GET", "/api/v1/workorders", headers={"X-Client-Profile": "mobile"}
            )
            st_gz, hdrs_gz, body_gz, _ = raw_http_request(
                cluster.gw_port,
                "GET",
                "/api/v1/workorders",
                headers={"X-Client-Profile": "mobile", "Accept-Encoding": "gzip"},
            )
            mobile_data = decode_json_body(hdrs_raw, body_raw)
            mobile_gz_data = decode_json_body(hdrs_gz, body_gz)
            m_items = mobile_data.get("items", [])

            schema_errs = []
            for it in m_items:
                missing = REQUIRED_MOBILE_FIELDS - set(it.keys())
                leaked = DISALLOWED_SLIM_FIELDS & set(it.keys())
                if missing:
                    schema_errs.append(f"{it.get('id')}: missing {sorted(missing)}")
                    break
                if leaked:
                    schema_errs.append(f"{it.get('id')}: leaked desktop keys {sorted(leaked)}")
                    break
                if not isinstance(it.get("summary"), str) or len(it["summary"]) > 120:
                    schema_errs.append(f"{it.get('id')}: invalid summary len={len(str(it.get('summary')))}")
                    break
                if not isinstance(it.get("parts_count"), int):
                    schema_errs.append(f"{it.get('id')}: parts_count not int")
                    break

            mobile_raw_len = len(body_raw)
            mobile_gz_len = len(body_gz)
            ratio = (mobile_raw_len / desktop_raw_len) if desktop_raw_len > 0 else 1.0
            metrics["mobile_uncompressed_bytes"] = mobile_raw_len
            metrics["mobile_gzip_wire_bytes"] = mobile_gz_len
            metrics["mobile_vs_desktop_raw_ratio"] = round(ratio, 4)

            ok = (
                st_raw == 200
                and st_gz == 200
                and hdrs_raw.get("x-resolved-profile") == "mobile"
                and hdrs_gz.get("x-resolved-profile") == "mobile"
                and hdrs_gz.get("content-encoding", "").lower() == "gzip"
                and header_has_vary_tokens(hdrs_gz, {"x-client-profile", "accept-encoding"})
                and len(m_items) == 48
                and len(mobile_gz_data.get("items", [])) == 48
                and not schema_errs
                and ratio <= 0.40
                and mobile_gz_len <= 12288
            )
            record(
                "mobile_projection_and_gzip_sla",
                ok,
                f"raw={mobile_raw_len}B ({ratio*100:.1f}% of desktop), gzip={mobile_gz_len}B (limit 12288B), enc={hdrs_gz.get('content-encoding', '')!r}, errs={schema_errs}",
            )
        except Exception as e:
            record("mobile_projection_and_gzip_sla", False, str(e))

        # 7. CLI profile + NDJSON + real wo-cli binary
        try:
            st_cli, hdrs_cli, raw_cli, _ = raw_http_request(
                cluster.gw_port, "GET", "/api/v1/workorders", headers={"X-Client-Profile": "cli"}
            )
            cli_data = decode_json_body(hdrs_cli, raw_cli)
            cli_items = cli_data.get("items", [])
            cli_errs = []
            for it in cli_items:
                if not REQUIRED_CLI_FIELDS.issubset(set(it.keys())):
                    cli_errs.append("missing cli fields")
                    break
                if DISALLOWED_SLIM_FIELDS & set(it.keys()):
                    cli_errs.append("leaked heavy desktop fields in cli profile")
                    break

            st_nd, hdrs_nd, raw_nd, _ = raw_http_request(
                cluster.gw_port,
                "GET",
                "/api/v1/workorders?format=ndjson",
                headers={"X-Client-Profile": "cli"},
            )
            nd_lines = [ln for ln in raw_nd.decode("utf-8", errors="replace").splitlines() if ln.strip()]
            nd_ok = (
                st_nd == 200
                and hdrs_nd.get("content-type", "").lower().startswith("application/x-ndjson")
                and len(nd_lines) == 48
                and all(REQUIRED_CLI_FIELDS.issubset(set(json.loads(ln).keys())) for ln in nd_lines[:5])
            )

            gw_url = f"http://127.0.0.1:{cluster.gw_port}"
            cli_bin = str(cluster.bin_dir / "wo-cli")

            p_list = subprocess.run([cli_bin, "list", "--gateway", gw_url], capture_output=True, text=True, timeout=10)
            p_sync = subprocess.run([cli_bin, "sync", "--gateway", gw_url, "--cursor", "40", "--limit", "10"], capture_output=True, text=True, timeout=10)
            sync_out = json.loads(p_sync.stdout) if p_sync.returncode == 0 and p_sync.stdout.strip() else {}

            replay_file = tmp_root / "cli_replay.json"
            replay_file.write_text(
                json.dumps(
                    {
                        "client_id": "cli-verifier-01",
                        "operations": [
                            {
                                "op_id": "cli-op-note-1",
                                "type": "add_note",
                                "workorder_id": "wo-1005",
                                "expected_version": 1,
                                "payload": {"actor": "Tech-Kai-05", "note": "CLI replay telemetry check"},
                            }
                        ],
                    }
                )
            )
            p_rep = subprocess.run([cli_bin, "replay", "--gateway", gw_url, "--file", str(replay_file)], capture_output=True, text=True, timeout=10)
            rep_out = json.loads(p_rep.stdout) if p_rep.returncode == 0 and p_rep.stdout.strip() else {}

            ok = (
                st_cli == 200
                and hdrs_cli.get("x-resolved-profile") == "cli"
                and len(cli_items) == 48
                and not cli_errs
                and nd_ok
                and p_list.returncode == 0
                and "WO-1001" in p_list.stdout
                and p_sync.returncode == 0
                and len(sync_out.get("changes", [])) >= 8
                and p_rep.returncode == 0
                and rep_out.get("results", [{}])[0].get("status") == "applied"
            )
            record(
                "cli_profile_ndjson_and_binary",
                ok,
                f"ndjson_lines={len(nd_lines)} cli_list_rc={p_list.returncode} cli_sync_rc={p_sync.returncode} cli_replay_rc={p_rep.returncode} errs={cli_errs}",
            )
        except Exception as e:
            record("cli_profile_ndjson_and_binary", False, str(e))

        # 8. Monotonic cursor delta sync
        try:
            st_bad_c, _, _, _ = raw_http_request(cluster.gw_port, "GET", "/api/v1/sync/workorders?cursor=-5")
            st_bad_l, _, _, _ = raw_http_request(cluster.gw_port, "GET", "/api/v1/sync/workorders?cursor=0&limit=500")

            cursor = 0
            seen_ids: set[str] = set()
            all_seqs: list[int] = []
            pages = 0
            sync_errs = []
            last_server_seq = 0

            while True:
                pages += 1
                if pages > 20:
                    sync_errs.append("pagination exceeded 20 pages (possible infinite loop)")
                    break
                st, hdrs, raw, _ = raw_http_request(
                    cluster.gw_port,
                    "GET",
                    f"/api/v1/sync/workorders?cursor={cursor}&limit=15",
                    headers={"X-Client-Profile": "mobile", "Accept-Encoding": "gzip"},
                )
                if st != 200:
                    sync_errs.append(f"page {pages}: HTTP {st}")
                    break
                if hdrs.get("x-resolved-profile") != "mobile":
                    sync_errs.append(f"page {pages}: wrong profile {hdrs.get('x-resolved-profile')!r}")
                    break
                body = decode_json_body(hdrs, raw)
                changes = body.get("changes", [])
                last_server_seq = int(body.get("server_seq", 0))
                page_seqs = [int(c["seq"]) for c in changes]
                if page_seqs != sorted(page_seqs) or any(s <= cursor for s in page_seqs):
                    sync_errs.append(f"page {pages}: non-monotonic seqs {page_seqs} for cursor={cursor}")
                    break
                for c in changes:
                    if DISALLOWED_SLIM_FIELDS & set(c.keys()):
                        sync_errs.append(f"page {pages}: leaked desktop field in mobile sync")
                        break
                    if c["id"] in seen_ids:
                        sync_errs.append(f"page {pages}: duplicate id {c['id']}")
                        break
                    seen_ids.add(c["id"])
                all_seqs.extend(page_seqs)
                next_cursor = int(body.get("next_cursor", cursor))
                if changes and next_cursor != page_seqs[-1]:
                    sync_errs.append(f"page {pages}: next_cursor={next_cursor} != last seq {page_seqs[-1]}")
                    break
                cursor = next_cursor
                if not body.get("has_more"):
                    break

            # Mutate wo-1001 and verify delta sync picks up ONLY wo-1001 with strictly higher seq
            st_u, hdrs_u, raw_u, _ = raw_http_request(
                cluster.gw_port,
                "PATCH",
                "/api/v1/workorders/wo-1001/status",
                body=json.dumps({"status": "in_progress", "note": "Delta sync mutation check"}).encode(),
            )
            upd = decode_json_body(hdrs_u, raw_u) if st_u == 200 else {}
            st_d, hdrs_d, raw_d, _ = raw_http_request(
                cluster.gw_port,
                "GET",
                f"/api/v1/sync/workorders?cursor={cursor}&limit=20",
                headers={"X-Client-Profile": "mobile"},
            )
            delta = decode_json_body(hdrs_d, raw_d) if st_d == 200 else {}
            d_changes = delta.get("changes", [])

            delta_ok = (
                st_u == 200
                and st_d == 200
                and len(d_changes) == 1
                and d_changes[0].get("id") == "wo-1001"
                and int(d_changes[0].get("seq", 0)) > cursor
                and int(d_changes[0].get("seq", 0)) == int(upd.get("seq", -1))
                and int(delta.get("next_cursor", 0)) == int(upd.get("seq", -1))
                and delta.get("has_more") is False
            )

            # Subsequent sync from new cursor returns empty changes
            st_e, hdrs_e, raw_e, _ = raw_http_request(
                cluster.gw_port,
                "GET",
                f"/api/v1/sync/workorders?cursor={delta.get('next_cursor', 0)}&limit=20",
            )
            empty_delta = decode_json_body(hdrs_e, raw_e) if st_e == 200 else {}
            empty_ok = st_e == 200 and empty_delta.get("changes") == [] and empty_delta.get("has_more") is False

            ok = (
                st_bad_c == 400
                and st_bad_l == 400
                and not sync_errs
                and len(seen_ids) == 48
                and all_seqs == sorted(all_seqs)
                and delta_ok
                and empty_ok
            )
            record(
                "monotonic_cursor_delta_sync",
                ok,
                f"pages={pages} seen={len(seen_ids)} delta_ok={delta_ok} empty_ok={empty_ok} bad_params=({st_bad_c},{st_bad_l}) errs={sync_errs}",
            )
        except Exception as e:
            record("monotonic_cursor_delta_sync", False, str(e))

        # 9. Offline replay: validation, sequential idempotency, 16x concurrent race idempotency, conflict + partial batch, insufficient stock
        seq_created_wo_id = ""
        part3_after_seq = -1
        part4_after_race = -1
        try:
            def get_sku_avail(sku: str) -> int:
                s, h, r, _ = raw_http_request(cluster.gw_port, "GET", f"/api/v1/inventory?sku={sku}")
                assert s == 200
                items = decode_json_body(h, r)["items"]
                assert len(items) == 1
                return int(items[0]["available_qty"])

            def count_orders() -> int:
                s, h, r, _ = raw_http_request(cluster.gw_port, "GET", "/api/v1/workorders")
                assert s == 200
                return int(decode_json_body(h, r)["total"])

            st_empty, _, _, _ = raw_http_request(
                cluster.gw_port,
                "POST",
                "/api/v1/offline/replay",
                body=json.dumps({"client_id": "c1", "operations": []}).encode(),
            )
            st_malformed, _, _, _ = raw_http_request(
                cluster.gw_port, "POST", "/api/v1/offline/replay", body=b"{not-json"
            )

            p3_before = get_sku_avail("PART-003")
            orders_before = count_orders()

            seq_payload = json.dumps(
                {
                    "client_id": "mobile-tech-01",
                    "operations": [
                        {
                            "op_id": "op-seq-create-1",
                            "type": "create_order",
                            "payload": {
                                "title": "Offline Created Pump Valve Check",
                                "priority": "high",
                                "hub": "north-grid",
                                "assignee": "Tech-Alex-01",
                                "description": "Created while disconnected in underground tunnel.",
                                "parts_list": [{"sku": "PART-003", "qty": 2}],
                            },
                        }
                    ],
                }
            ).encode()

            st1, h1, r1, _ = raw_http_request(cluster.gw_port, "POST", "/api/v1/offline/replay", body=seq_payload)
            b1 = decode_json_body(h1, r1)
            res1 = b1["results"][0]
            seq_created_wo_id = res1.get("workorder_id", "")

            st2, h2, r2, _ = raw_http_request(cluster.gw_port, "POST", "/api/v1/offline/replay", body=seq_payload)
            b2 = decode_json_body(h2, r2)
            res2 = b2["results"][0]

            part3_after_seq = get_sku_avail("PART-003")
            orders_after_seq = count_orders()
            seq_idem_ok = (
                st1 == 200
                and st2 == 200
                and res1.get("status") == "applied"
                and res2.get("status") == "duplicate"
                and res1.get("workorder_id") == res2.get("workorder_id") != ""
                and res1.get("version") == res2.get("version") == 1
                and part3_after_seq == p3_before - 2
                and orders_after_seq == orders_before + 1
            )

            # 16x concurrent duplicate replay race storm
            p4_before = get_sku_avail("PART-004")
            orders_before_race = count_orders()
            race_payload = json.dumps(
                {
                    "client_id": "mobile-race-01",
                    "operations": [
                        {
                            "op_id": "op-race-create-1",
                            "type": "create_order",
                            "payload": {
                                "title": "Concurrent Replay Race Order",
                                "priority": "critical",
                                "hub": "south-port",
                                "assignee": "Tech-Lin-02",
                                "description": "Simultaneous retry storm idempotency verification.",
                                "parts_list": [{"sku": "PART-004", "qty": 3}],
                            },
                        }
                    ],
                }
            ).encode()

            def fire_race(_: int) -> tuple[int, dict[str, Any]]:
                s, h, r, _ = raw_http_request(cluster.gw_port, "POST", "/api/v1/offline/replay", body=race_payload)
                return s, decode_json_body(h, r)

            with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
                race_outs = list(pool.map(fire_race, range(16)))

            race_statuses = [o[1]["results"][0]["status"] for o in race_outs if o[0] == 200]
            race_wo_ids = {o[1]["results"][0]["workorder_id"] for o in race_outs if o[0] == 200}
            part4_after_race = get_sku_avail("PART-004")
            orders_after_race = count_orders()
            race_ok = (
                len(race_statuses) == 16
                and race_statuses.count("applied") == 1
                and race_statuses.count("duplicate") == 15
                and len(race_wo_ids) == 1
                and "" not in race_wo_ids
                and part4_after_race == p4_before - 3
                and orders_after_race == orders_before_race + 1
            )

            # Optimistic conflict + partial batch continuation
            _, h_g2, r_g2, _ = raw_http_request(cluster.gw_port, "GET", "/api/v1/workorders/wo-1002")
            wo2_before = decode_json_body(h_g2, r_g2)
            stale_ver = int(wo2_before["version"])
            # Advance wo-1002 so stale_ver becomes outdated
            st_adv, h_adv, r_adv, _ = raw_http_request(
                cluster.gw_port,
                "PATCH",
                "/api/v1/workorders/wo-1002/status",
                body=json.dumps({"status": "in_progress", "expected_version": stale_ver}).encode(),
            )
            assert st_adv == 200
            wo2_now = decode_json_body(h_adv, r_adv)
            cur_ver = int(wo2_now["version"])

            _, h_g3, r_g3, _ = raw_http_request(cluster.gw_port, "GET", "/api/v1/workorders/wo-1003")
            wo3_ver = int(decode_json_body(h_g3, r_g3)["version"])

            mixed_batch = json.dumps(
                {
                    "client_id": "mobile-conflict-01",
                    "operations": [
                        {
                            "op_id": "op-stale-conflict-1",
                            "type": "update_status",
                            "workorder_id": "wo-1002",
                            "expected_version": stale_ver,
                            "payload": {"status": "completed", "note": "Should conflict"},
                        },
                        {
                            "op_id": "op-valid-note-after-conflict",
                            "type": "add_note",
                            "workorder_id": "wo-1003",
                            "expected_version": wo3_ver,
                            "payload": {"actor": "Tech-Sam-03", "note": "Must still apply after earlier conflict"},
                        },
                    ],
                }
            ).encode()
            st_mb, h_mb, r_mb, _ = raw_http_request(cluster.gw_port, "POST", "/api/v1/offline/replay", body=mixed_batch)
            mb = decode_json_body(h_mb, r_mb)
            _, h_g2_after, r_g2_after, _ = raw_http_request(cluster.gw_port, "GET", "/api/v1/workorders/wo-1002")
            wo2_after = decode_json_body(h_g2_after, r_g2_after)

            conflict_ok = (
                st_mb == 200
                and len(mb.get("results", [])) == 2
                and mb["results"][0].get("status") == "conflict"
                and int(mb["results"][0].get("server_version", -1)) == cur_ver
                and wo2_after["status"] == "in_progress"
                and int(wo2_after["version"]) == cur_ver
                and mb["results"][1].get("status") == "applied"
                and int(mb["results"][1].get("version", -1)) == wo3_ver + 1
            )

            # Insufficient stock rejection (no phantom order)
            p5_before = get_sku_avail("PART-005")
            orders_before_rej = count_orders()
            rej_batch = json.dumps(
                {
                    "client_id": "mobile-reject-01",
                    "operations": [
                        {
                            "op_id": "op-insufficient-stock-1",
                            "type": "create_order",
                            "payload": {
                                "title": "Impossible Spare Parts Demand",
                                "priority": "low",
                                "hub": "west-ridge",
                                "parts_list": [{"sku": "PART-005", "qty": 99999}],
                            },
                        }
                    ],
                }
            ).encode()
            st_rj, h_rj, r_rj, _ = raw_http_request(cluster.gw_port, "POST", "/api/v1/offline/replay", body=rej_batch)
            rj = decode_json_body(h_rj, r_rj)
            reject_ok = (
                st_rj == 200
                and rj["results"][0].get("status") == "rejected"
                and get_sku_avail("PART-005") == p5_before
                and count_orders() == orders_before_rej
            )

            ok = st_empty == 400 and st_malformed == 400 and seq_idem_ok and race_ok and conflict_ok and reject_ok
            record(
                "offline_replay_idempotency_conflicts_and_concurrency",
                ok,
                f"validation=({st_empty},{st_malformed}) seq_idem={seq_idem_ok} race_16x={race_ok} conflict_partial={conflict_ok} stock_reject={reject_ok}",
            )
        except Exception as e:
            record("offline_replay_idempotency_conflicts_and_concurrency", False, str(e))

        # 10. Restart durability & post-restart idempotency & monotonic seq
        try:
            _, h_pre, r_pre, _ = raw_http_request(cluster.gw_port, "GET", "/api/v1/workorders")
            pre_data = decode_json_body(h_pre, r_pre)
            pre_seq = int(pre_data["server_seq"])
            pre_total = int(pre_data["total"])

            cluster.stop()
            cluster.start()

            _, h_post, r_post, _ = raw_http_request(cluster.gw_port, "GET", "/api/v1/workorders")
            post_data = decode_json_body(h_post, r_post)
            _, h_wo, r_wo, _ = raw_http_request(cluster.gw_port, "GET", f"/api/v1/workorders/{seq_created_wo_id}")
            _, h_p3, r_p3, _ = raw_http_request(cluster.gw_port, "GET", "/api/v1/inventory?sku=PART-003")
            p3_reloaded = int(decode_json_body(h_p3, r_p3)["items"][0]["available_qty"])

            # Replay pre-restart op_id after restart -> MUST still be duplicate!
            dup_after_restart_payload = json.dumps(
                {
                    "client_id": "mobile-tech-01",
                    "operations": [
                        {
                            "op_id": "op-seq-create-1",
                            "type": "create_order",
                            "payload": {
                                "title": "Offline Created Pump Valve Check",
                                "priority": "high",
                                "hub": "north-grid",
                                "parts_list": [{"sku": "PART-003", "qty": 2}],
                            },
                        }
                    ],
                }
            ).encode()
            st_dr, h_dr, r_dr, _ = raw_http_request(cluster.gw_port, "POST", "/api/v1/offline/replay", body=dup_after_restart_payload)
            dr = decode_json_body(h_dr, r_dr)
            _, h_p3_after, r_p3_after, _ = raw_http_request(cluster.gw_port, "GET", "/api/v1/inventory?sku=PART-003")
            p3_after_dup = int(decode_json_body(h_p3_after, r_p3_after)["items"][0]["available_qty"])

            # Create new order after restart -> seq MUST strictly exceed pre_seq
            new_after_payload = json.dumps(
                {
                    "client_id": "mobile-post-restart",
                    "operations": [
                        {
                            "op_id": "op-post-restart-1",
                            "type": "create_order",
                            "payload": {
                                "title": "Post Restart Monotonic Order",
                                "priority": "medium",
                                "hub": "east-valley",
                            },
                        }
                    ],
                }
            ).encode()
            st_nr, h_nr, r_nr, _ = raw_http_request(cluster.gw_port, "POST", "/api/v1/offline/replay", body=new_after_payload)
            nr = decode_json_body(h_nr, r_nr)
            new_seq = int(nr["results"][0].get("seq", 0))

            st_sy, h_sy, r_sy, _ = raw_http_request(
                cluster.gw_port, "GET", f"/api/v1/sync/workorders?cursor={pre_seq}&limit=20"
            )
            sy = decode_json_body(h_sy, r_sy)

            ok = (
                int(post_data["total"]) == pre_total
                and int(post_data["server_seq"]) == pre_seq
                and decode_json_body(h_wo, r_wo).get("id") == seq_created_wo_id
                and p3_reloaded == part3_after_seq
                and st_dr == 200
                and dr["results"][0].get("status") == "duplicate"
                and dr["results"][0].get("workorder_id") == seq_created_wo_id
                and p3_after_dup == part3_after_seq
                and st_nr == 200
                and nr["results"][0].get("status") == "applied"
                and new_seq > pre_seq
                and st_sy == 200
                and len(sy.get("changes", [])) == 1
                and int(sy["changes"][0]["seq"]) == new_seq
            )
            record(
                "restart_durability_and_post_restart_idempotency",
                ok,
                f"pre_seq={pre_seq} post_restart_new_seq={new_seq} dup_status={dr['results'][0].get('status')} p3={p3_reloaded}->{p3_after_dup}",
            )
        except Exception as e:
            record("restart_durability_and_post_restart_idempotency", False, str(e))

        # 11. 100 concurrent mixed-profile requests P95 < 100ms SLA
        try:
            workload = []
            for i in range(100):
                kind = i % 4
                if kind == 0:
                    workload.append(("/api/v1/workorders", {"X-Client-Profile": "desktop", "Accept-Encoding": "gzip"}))
                elif kind == 1:
                    workload.append(("/api/v1/workorders", {"X-Client-Profile": "mobile", "Accept-Encoding": "gzip"}))
                elif kind == 2:
                    workload.append(("/api/v1/workorders?format=ndjson", {"X-Client-Profile": "cli"}))
                else:
                    workload.append(("/api/v1/sync/workorders?cursor=10&limit=20", {"X-Client-Profile": "mobile", "Accept-Encoding": "gzip"}))

            # Warm up 1 request per profile before measuring steady-state P95
            for path, hdr in workload[:4]:
                raw_http_request(cluster.gw_port, "GET", path, headers=hdr)

            workers = 10
            chunks = [workload[i::workers] for i in range(workers)]

            def run_worker(batch: list[tuple[str, dict[str, str]]]) -> list[tuple[int, float]]:
                res: list[tuple[int, float]] = []
                conn = http.client.HTTPConnection("127.0.0.1", cluster.gw_port, timeout=8.0)
                try:
                    for path, hdr in batch:
                        t0 = time.perf_counter()
                        conn.request("GET", path, headers=hdr)
                        resp = conn.getresponse()
                        resp.read()
                        ms = (time.perf_counter() - t0) * 1000.0
                        res.append((resp.status, ms))
                finally:
                    conn.close()
                return res

            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
                outs = [item for sub in pool.map(run_worker, chunks) for item in sub]

            errors_cnt = sum(1 for st, _ in outs if st != 200)
            latencies = sorted(ms for _, ms in outs)
            p50 = latencies[int(len(latencies) * 0.50)]
            p95 = latencies[min(len(latencies) - 1, int(len(latencies) * 0.95))]
            p99 = latencies[min(len(latencies) - 1, int(len(latencies) * 0.99))]
            metrics["concurrent_100_errors"] = errors_cnt
            metrics["concurrent_100_p50_ms"] = round(p50, 2)
            metrics["concurrent_100_p95_ms"] = round(p95, 2)
            metrics["concurrent_100_p99_ms"] = round(p99, 2)

            ok = errors_cnt == 0 and p95 < 100.0
            record(
                "concurrent_mixed_profile_p95_sla",
                ok,
                f"requests=100 errors={errors_cnt} p50={p50:.2f}ms p95={p95:.2f}ms p99={p99:.2f}ms (SLA < 100ms)",
            )
        except Exception as e:
            record("concurrent_mixed_profile_p95_sla", False, str(e))

    finally:
        cluster.stop()
        shutil.rmtree(tmp_root, ignore_errors=True)

    return _finalize(checks, metrics)


def _finalize(checks: list[dict[str, Any]], metrics: dict[str, Any]) -> dict[str, Any]:
    all_passed = bool(checks) and all(c["passed"] for c in checks)
    return {
        "suite": "api_concurrency_durability_perf",
        "reward": 1 if all_passed else 0,
        "passed_count": sum(1 for c in checks if c["passed"]),
        "total_count": len(checks),
        "metrics": metrics,
        "checks": checks,
    }


# Pytest entrypoint when run via `pytest verifier/test_api_and_perf.py`
def test_fieldops_api_and_perf_contract() -> None:
    default_ws = Path(__file__).resolve().parent.parent / "workspace"
    ws = Path(os.environ.get("WORKSPACE_DIR", str(default_ws)))
    result = run_verification(ws)
    failed = [c for c in result["checks"] if not c["passed"]]
    assert result["reward"] == 1, f"API/Perf verification failed: {json.dumps(failed, indent=2)}"


def main() -> int:
    parser = argparse.ArgumentParser(description="FieldOps Hub Black-Box API & Perf Verifier")
    default_ws = Path(__file__).resolve().parent.parent / "workspace"
    parser.add_argument("--workspace", default=str(default_ws), help="Path to workspace directory")
    parser.add_argument("--report", default="", help="Optional JSON report output path")
    args = parser.parse_args()

    result = run_verification(Path(args.workspace).resolve())
    if args.report:
        Path(args.report).parent.mkdir(parents=True, exist_ok=True)
        Path(args.report).write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))
    return 0 if result["reward"] == 1 else 1


if __name__ == "__main__":
    sys.exit(main())
