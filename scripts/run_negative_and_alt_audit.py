#!/usr/bin/env python3
"""
Negative / Cheat / Alternative-Valid-Implementation Audit Harness
for FieldOps Hub Benchmark (Problem #22447).

Runs the real verifier (verifier/verify.sh: Go -race + API + CLI + Concurrency +
Restart Durability + P95 + Real Headless Chromium Playwright E2E) against:
  1. baseline                       (expected reward = 0, desktop regression PASS)
  2. reference                      (expected reward = 1)
  3. alternative_valid_impl         (expected reward = 1; distinct Go + Flexbox UI impl)
  4. css_overflow_hidden_cheat      (expected reward = 0)
  5. no_field_projection_bloat      (expected reward = 0)
  6. skip_idempotency_dedup         (expected reward = 0)
  7. skip_conflict_detection        (expected reward = 0)
  8. non_monotonic_cursor           (expected reward = 0)
  9. break_desktop_regression       (expected reward = 0)
 10. fake_offline_ui_no_replay      (expected reward = 0)
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent.parent
WORKSPACE_SRC = ROOT / "workspace"
SOLVE_SH = ROOT / "solution" / "solve.sh"
VERIFY_SH = ROOT / "verifier" / "verify.sh"
REPORTS_DIR = ROOT / "reports"


# ---------------------------------------------------------------------------
# Genuinely Different Alternative Valid Implementation Builders
# ---------------------------------------------------------------------------

ALT_BFF_MIDDLEWARE_GO = r'''package bff

import (
	"bytes"
	"compress/gzip"
	"context"
	"encoding/json"
	"io"
	"net/http"
	"strings"
	"sync"
)

type ctxKey string

const resolvedProfileKey ctxKey = "alt_resolved_profile"

var altGzipPool = sync.Pool{
	New: func() any {
		zw, _ := gzip.NewWriterLevel(io.Discard, gzip.BestSpeed)
		return zw
	},
}

func profileFromContext(ctx context.Context) string {
	if v, ok := ctx.Value(resolvedProfileKey).(string); ok && v != "" {
		return v
	}
	return "desktop"
}

func negotiateClientProfile(r *http.Request) (string, bool) {
	if qp := strings.ToLower(strings.TrimSpace(r.URL.Query().Get("profile"))); qp != "" {
		return qp, qp == "desktop" || qp == "mobile" || qp == "cli"
	}
	if hp := strings.ToLower(strings.TrimSpace(r.Header.Get("X-Client-Profile"))); hp != "" {
		return hp, hp == "desktop" || hp == "mobile" || hp == "cli"
	}
	ua := strings.ToLower(r.Header.Get("User-Agent"))
	for _, needle := range []string{"mobile", "android", "iphone"} {
		if strings.Contains(ua, needle) {
			return "mobile", true
		}
	}
	return "desktop", true
}

func wantsGzipEncoding(r *http.Request) bool {
	for _, entry := range strings.Split(strings.ToLower(r.Header.Get("Accept-Encoding")), ",") {
		e := strings.TrimSpace(entry)
		if e == "gzip" {
			return true
		}
		if strings.HasPrefix(e, "gzip;") {
			if strings.Contains(e, "q=0") && !strings.Contains(e, "q=0.") {
				return false
			}
			return true
		}
	}
	return false
}

// NegotiateMiddleware resolves profile, emits Vary + X-Resolved-Profile, and rejects unknown profiles.
func NegotiateMiddleware(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if !strings.HasPrefix(r.URL.Path, "/api/") {
			next.ServeHTTP(w, r)
			return
		}
		prof, valid := negotiateClientProfile(r)
		w.Header().Set("Vary", "Accept-Encoding, X-Client-Profile")
		if !valid {
			w.Header().Set("X-Resolved-Profile", "desktop")
			sendResponse(w, r, http.StatusBadRequest, "application/json; charset=utf-8",
				[]byte(`{"error":"invalid_profile","message":"profile must be desktop, mobile, or cli"}`))
			return
		}
		w.Header().Set("X-Resolved-Profile", prof)
		ctx := context.WithValue(r.Context(), resolvedProfileKey, prof)
		next.ServeHTTP(w, r.WithContext(ctx))
	})
}

func sendResponse(w http.ResponseWriter, r *http.Request, code int, ctype string, raw []byte) {
	w.Header().Set("Content-Type", ctype)
	if wantsGzipEncoding(r) {
		var buf bytes.Buffer
		zw := altGzipPool.Get().(*gzip.Writer)
		zw.Reset(&buf)
		_, _ = zw.Write(raw)
		_ = zw.Close()
		altGzipPool.Put(zw)
		w.Header().Set("Content-Encoding", "gzip")
		w.WriteHeader(code)
		_, _ = w.Write(buf.Bytes())
		return
	}
	w.WriteHeader(code)
	_, _ = w.Write(raw)
}

func sendJSON(w http.ResponseWriter, r *http.Request, code int, v any) {
	raw, _ := json.Marshal(v)
	sendResponse(w, r, code, "application/json; charset=utf-8", raw)
}

// Dynamic map-based projection (completely distinct from reference struct projection).
func projectMapOrder(profile string, rec map[string]any) map[string]any {
	if profile == "desktop" {
		return rec
	}
	if profile == "cli" {
		return map[string]any{
			"id":       rec["id"],
			"code":     rec["code"],
			"status":   rec["status"],
			"priority": rec["priority"],
			"hub":      rec["hub"],
			"version":  rec["version"],
			"seq":      rec["seq"],
			"title":    rec["title"],
		}
	}
	// mobile projection
	partsCount := 0
	if pl, ok := rec["parts_list"].([]any); ok {
		partsCount = len(pl)
	} else if pc, ok := rec["parts_count"].(float64); ok {
		partsCount = int(pc)
	}
	desc, _ := rec["description"].(string)
	if desc == "" {
		desc, _ = rec["summary"].(string)
	}
	runes := []rune(strings.TrimSpace(desc))
	summary := string(runes)
	if len(runes) > 120 {
		summary = string(runes[:117]) + "..."
	}
	return map[string]any{
		"id":          rec["id"],
		"code":        rec["code"],
		"title":       rec["title"],
		"status":      rec["status"],
		"priority":    rec["priority"],
		"hub":         rec["hub"],
		"assignee":    rec["assignee"],
		"parts_count": partsCount,
		"version":     rec["version"],
		"seq":         rec["seq"],
		"updated_at":  rec["updated_at"],
		"summary":     summary,
	}
}
'''

ALT_BFF_GATEWAY_GO = r'''package bff

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"
)

type Gateway struct {
	orderEndpoint string
	invEndpoint   string
	staticRoot    string
	httpClient    *http.Client
}

func NewGateway(orderURL, inventoryURL, webDir string) *Gateway {
	return &Gateway{
		orderEndpoint: strings.TrimRight(orderURL, "/"),
		invEndpoint:   strings.TrimRight(inventoryURL, "/"),
		staticRoot:    webDir,
		httpClient: &http.Client{
			Timeout: 8 * time.Second,
			Transport: &http.Transport{
				MaxIdleConns:        256,
				MaxIdleConnsPerHost: 128,
				IdleConnTimeout:     60 * time.Second,
			},
		},
	}
}

func (g *Gateway) Handler() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /api/v1/health", g.dispatchHealth)
	mux.HandleFunc("GET /api/v1/workorders", g.dispatchList)
	mux.HandleFunc("GET /api/v1/workorders/{id}", g.dispatchGet)
	mux.HandleFunc("POST /api/v1/workorders", g.dispatchCreate)
	mux.HandleFunc("PATCH /api/v1/workorders/{id}/status", g.dispatchPatchStatus)
	mux.HandleFunc("POST /api/v1/workorders/{id}/notes", g.dispatchAddNote)
	mux.HandleFunc("GET /api/v1/inventory", g.dispatchInventory)
	mux.HandleFunc("GET /api/v1/sync/workorders", g.dispatchSync)
	mux.HandleFunc("POST /api/v1/offline/replay", g.dispatchReplay)

	fs := http.FileServer(http.Dir(g.staticRoot))
	mux.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) {
		if strings.HasPrefix(r.URL.Path, "/api/") {
			sendJSON(w, r, http.StatusNotFound, map[string]string{"error": "not_found"})
			return
		}
		if r.URL.Path == "/" || r.URL.Path == "/index.html" {
			idx := filepath.Join(g.staticRoot, "index.html")
			if _, err := os.Stat(idx); err == nil {
				http.ServeFile(w, r, idx)
				return
			}
		}
		fs.ServeHTTP(w, r)
	})

	return NegotiateMiddleware(mux)
}

func (g *Gateway) callBackend(r *http.Request, method, endpoint string, body []byte) (int, []byte, error) {
	var rd io.Reader
	if body != nil {
		rd = bytes.NewReader(body)
	}
	req, err := http.NewRequestWithContext(r.Context(), method, endpoint, rd)
	if err != nil {
		return 0, nil, err
	}
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	if ik := r.Header.Get("Idempotency-Key"); ik != "" {
		req.Header.Set("Idempotency-Key", ik)
	}
	resp, err := g.httpClient.Do(req)
	if err != nil {
		return 0, nil, err
	}
	defer resp.Body.Close()
	data, err := io.ReadAll(resp.Body)
	return resp.StatusCode, data, err
}

func (g *Gateway) dispatchHealth(w http.ResponseWriter, r *http.Request) {
	oCode, _, oErr := g.callBackend(r, http.MethodGet, g.orderEndpoint+"/healthz", nil)
	iCode, _, iErr := g.callBackend(r, http.MethodGet, g.invEndpoint+"/healthz", nil)
	deps := map[string]string{"order": "down", "inventory": "down"}
	if oErr == nil && oCode == 200 {
		deps["order"] = "ok"
	}
	if iErr == nil && iCode == 200 {
		deps["inventory"] = "ok"
	}
	st := http.StatusOK
	overall := "ok"
	if deps["order"] != "ok" || deps["inventory"] != "ok" {
		st = http.StatusServiceUnavailable
		overall = "degraded"
	}
	sendJSON(w, r, st, map[string]any{"status": overall, "service": "gateway-bff", "dependencies": deps})
}

func (g *Gateway) dispatchList(w http.ResponseWriter, r *http.Request) {
	prof := profileFromContext(r.Context())
	q := url.Values{}
	for _, k := range []string{"status", "hub", "priority", "limit", "offset"} {
		if val := strings.TrimSpace(r.URL.Query().Get(k)); val != "" {
			q.Set(k, val)
		}
	}
	if prof != "desktop" {
		q.Set("view", "slim")
	}
	target := g.orderEndpoint + "/internal/v1/workorders"
	if enc := q.Encode(); enc != "" {
		target += "?" + enc
	}
	code, raw, err := g.callBackend(r, http.MethodGet, target, nil)
	if err != nil {
		sendJSON(w, r, http.StatusBadGateway, map[string]string{"error": err.Error()})
		return
	}
	if code != 200 {
		sendResponse(w, r, code, "application/json; charset=utf-8", raw)
		return
	}
	if prof == "desktop" {
		sendResponse(w, r, http.StatusOK, "application/json; charset=utf-8", raw)
		return
	}

	var envelope struct {
		Items     []map[string]any `json:"items"`
		Total     int              `json:"total"`
		ServerSeq int64            `json:"server_seq"`
	}
	if err := json.Unmarshal(raw, &envelope); err != nil {
		sendJSON(w, r, http.StatusBadGateway, map[string]string{"error": "upstream decode error"})
		return
	}

	projected := make([]map[string]any, 0, len(envelope.Items))
	for _, item := range envelope.Items {
		projected = append(projected, projectMapOrder(prof, item))
	}

	if prof == "cli" && strings.EqualFold(strings.TrimSpace(r.URL.Query().Get("format")), "ndjson") {
		var buf bytes.Buffer
		enc := json.NewEncoder(&buf)
		for _, p := range projected {
			_ = enc.Encode(p)
		}
		sendResponse(w, r, http.StatusOK, "application/x-ndjson", buf.Bytes())
		return
	}

	sendJSON(w, r, http.StatusOK, map[string]any{
		"profile":    prof,
		"items":      projected,
		"total":      envelope.Total,
		"server_seq": envelope.ServerSeq,
	})
}

func (g *Gateway) dispatchGet(w http.ResponseWriter, r *http.Request) {
	id := url.PathEscape(r.PathValue("id"))
	code, raw, err := g.callBackend(r, http.MethodGet, g.orderEndpoint+"/internal/v1/workorders/"+id, nil)
	if err != nil {
		sendJSON(w, r, http.StatusBadGateway, map[string]string{"error": err.Error()})
		return
	}
	sendResponse(w, r, code, "application/json; charset=utf-8", raw)
}

func (g *Gateway) dispatchCreate(w http.ResponseWriter, r *http.Request) {
	body, _ := io.ReadAll(r.Body)
	code, raw, err := g.callBackend(r, http.MethodPost, g.orderEndpoint+"/internal/v1/workorders", body)
	if err != nil {
		sendJSON(w, r, http.StatusBadGateway, map[string]string{"error": err.Error()})
		return
	}
	sendResponse(w, r, code, "application/json; charset=utf-8", raw)
}

func (g *Gateway) dispatchPatchStatus(w http.ResponseWriter, r *http.Request) {
	id := url.PathEscape(r.PathValue("id"))
	body, _ := io.ReadAll(r.Body)
	code, raw, err := g.callBackend(r, http.MethodPatch, g.orderEndpoint+"/internal/v1/workorders/"+id+"/status", body)
	if err != nil {
		sendJSON(w, r, http.StatusBadGateway, map[string]string{"error": err.Error()})
		return
	}
	sendResponse(w, r, code, "application/json; charset=utf-8", raw)
}

func (g *Gateway) dispatchAddNote(w http.ResponseWriter, r *http.Request) {
	id := url.PathEscape(r.PathValue("id"))
	body, _ := io.ReadAll(r.Body)
	code, raw, err := g.callBackend(r, http.MethodPost, g.orderEndpoint+"/internal/v1/workorders/"+id+"/notes", body)
	if err != nil {
		sendJSON(w, r, http.StatusBadGateway, map[string]string{"error": err.Error()})
		return
	}
	sendResponse(w, r, code, "application/json; charset=utf-8", raw)
}

func (g *Gateway) dispatchInventory(w http.ResponseWriter, r *http.Request) {
	target := g.invEndpoint + "/internal/v1/items"
	if r.URL.RawQuery != "" {
		target += "?" + r.URL.RawQuery
	}
	code, raw, err := g.callBackend(r, http.MethodGet, target, nil)
	if err != nil {
		sendJSON(w, r, http.StatusBadGateway, map[string]string{"error": err.Error()})
		return
	}
	sendResponse(w, r, code, "application/json; charset=utf-8", raw)
}

func (g *Gateway) dispatchSync(w http.ResponseWriter, r *http.Request) {
	prof := profileFromContext(r.Context())
	cursor := int64(0)
	if rawC := strings.TrimSpace(r.URL.Query().Get("cursor")); rawC != "" {
		c, err := strconv.ParseInt(rawC, 10, 64)
		if err != nil || c < 0 {
			sendJSON(w, r, http.StatusBadRequest, map[string]string{"error": "invalid_cursor"})
			return
		}
		cursor = c
	}
	limit := 20
	if rawL := strings.TrimSpace(r.URL.Query().Get("limit")); rawL != "" {
		l, err := strconv.Atoi(rawL)
		if err != nil || l < 1 || l > 100 {
			sendJSON(w, r, http.StatusBadRequest, map[string]string{"error": "invalid_limit"})
			return
		}
		limit = l
	}

	target := fmt.Sprintf("%s/internal/v1/sync/workorders?cursor=%d&limit=%d", g.orderEndpoint, cursor, limit)
	code, raw, err := g.callBackend(r, http.MethodGet, target, nil)
	if err != nil {
		sendJSON(w, r, http.StatusBadGateway, map[string]string{"error": err.Error()})
		return
	}
	if code != 200 {
		sendResponse(w, r, code, "application/json; charset=utf-8", raw)
		return
	}

	var env struct {
		Cursor     int64            `json:"cursor"`
		NextCursor int64            `json:"next_cursor"`
		ServerSeq  int64            `json:"server_seq"`
		HasMore    bool             `json:"has_more"`
		Changes    []map[string]any `json:"changes"`
	}
	if err := json.Unmarshal(raw, &env); err != nil {
		sendJSON(w, r, http.StatusBadGateway, map[string]string{"error": "decode error"})
		return
	}
	projected := make([]map[string]any, 0, len(env.Changes))
	for _, ch := range env.Changes {
		projected = append(projected, projectMapOrder(prof, ch))
	}
	sendJSON(w, r, http.StatusOK, map[string]any{
		"profile":     prof,
		"cursor":      env.Cursor,
		"next_cursor": env.NextCursor,
		"server_seq":  env.ServerSeq,
		"has_more":    env.HasMore,
		"changes":     projected,
	})
}

func (g *Gateway) dispatchReplay(w http.ResponseWriter, r *http.Request) {
	body, err := io.ReadAll(r.Body)
	if err != nil || len(bytes.TrimSpace(body)) == 0 {
		sendJSON(w, r, http.StatusBadRequest, map[string]string{"error": "empty_body"})
		return
	}
	var check struct {
		ClientID   string            `json:"client_id"`
		Operations []json.RawMessage `json:"operations"`
	}
	if err := json.Unmarshal(body, &check); err != nil || strings.TrimSpace(check.ClientID) == "" || len(check.Operations) == 0 {
		sendJSON(w, r, http.StatusBadRequest, map[string]string{"error": "invalid_replay_payload"})
		return
	}
	code, raw, err := g.callBackend(r, http.MethodPost, g.orderEndpoint+"/internal/v1/offline/replay", body)
	if err != nil {
		sendJSON(w, r, http.StatusBadGateway, map[string]string{"error": err.Error()})
		return
	}
	sendResponse(w, r, code, "application/json; charset=utf-8", raw)
}
'''

# Completely distinct Flexbox + <details> + <ul>/<li role="listitem"> Web UI
ALT_WEB_INDEX = r'''<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>FieldOps Hub — Alternative Flexbox UI</title>
  <link rel="stylesheet" href="/styles.css" />
</head>
<body>
  <div class="fo-root">
    <header class="fo-header">
      <div class="fo-brand">
        <strong>FieldOps Hub</strong>
        <span id="fo-mode-badge" class="fo-pill">desktop</span>
      </div>
      <div class="fo-toolbar">
        <button id="fo-inv-toggle" type="button" class="fo-btn">Inventory</button>
        <button id="fo-create-open" type="button" class="fo-btn fo-btn-primary">Create Work Order</button>
      </div>
    </header>

    <section class="fo-sync-strip" aria-label="Offline Queue Controls">
      <div class="fo-sync-info">
        <span id="fo-conn-pill" class="fo-pill">Online</span>
        <span id="fo-pending-text" role="status" aria-live="polite">Pending Offline: 0</span>
      </div>
      <button id="fo-sync-now" type="button" class="fo-btn fo-btn-accent">Sync Now</button>
    </section>

    <details class="fo-filters">
      <summary class="fo-filter-toggle">Filters &amp; Regional Hubs</summary>
      <div class="fo-filter-row">
        <label>Hub
          <select id="fo-hub">
            <option value="">All</option>
            <option value="north-grid">north-grid</option>
            <option value="south-port">south-port</option>
            <option value="east-valley">east-valley</option>
            <option value="west-ridge">west-ridge</option>
          </select>
        </label>
        <label>Status
          <select id="fo-status">
            <option value="">All</option>
            <option value="open">open</option>
            <option value="assigned">assigned</option>
            <option value="in_progress">in_progress</option>
            <option value="completed">completed</option>
          </select>
        </label>
      </div>
    </details>

    <div id="fo-notice" class="fo-notice fo-hidden" role="status"></div>

    <section id="fo-inv-box" class="fo-panel fo-hidden" aria-label="Inventory">
      <h2>Spare Parts Stock</h2>
      <ul id="fo-inv-list" class="fo-inv-ul"></ul>
    </section>

    <main id="fo-mount" class="fo-main"></main>
  </div>

  <div id="fo-modal" class="fo-modal fo-hidden" role="dialog" aria-modal="true">
    <div class="fo-dialog">
      <h2>Create Work Order</h2>
      <form id="fo-form">
        <label class="fo-field">Title<input name="title" type="text" required /></label>
        <label class="fo-field">Hub
          <select name="hub">
            <option value="north-grid">north-grid</option>
            <option value="south-port">south-port</option>
            <option value="east-valley">east-valley</option>
            <option value="west-ridge">west-ridge</option>
          </select>
        </label>
        <label class="fo-field">Priority
          <select name="priority">
            <option value="low">low</option>
            <option value="medium" selected>medium</option>
            <option value="high">high</option>
            <option value="critical">critical</option>
          </select>
        </label>
        <label class="fo-field">Description<textarea name="description" rows="3"></textarea></label>
        <div class="fo-dialog-actions">
          <button type="button" id="fo-modal-cancel" class="fo-btn">Cancel</button>
          <button type="submit" class="fo-btn fo-btn-primary">Submit</button>
        </div>
      </form>
    </div>
  </div>
  <script type="module" src="/app.js"></script>
</body>
</html>
'''

ALT_WEB_STYLES = r'''* { box-sizing: border-box; }
html, body {
  margin: 0;
  padding: 0;
  max-width: 100%;
  font-family: system-ui, -apple-system, sans-serif;
  background: #eef2f6;
  color: #0f172a;
}
.fo-root {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 16px;
  max-width: 1408px;
  margin: 0 auto;
  width: 100%;
}
.fo-header, .fo-sync-strip {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  background: #ffffff;
  border: 1px solid #cbd5e1;
  border-radius: 10px;
  padding: 12px 14px;
}
.fo-brand, .fo-toolbar, .fo-sync-info {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.fo-pill {
  padding: 4px 10px;
  border-radius: 999px;
  background: #e2e8f0;
  font-size: 12px;
  font-weight: 700;
}
.fo-btn {
  min-height: 44px;
  padding: 8px 14px;
  border-radius: 8px;
  border: 1px solid #94a3b8;
  background: #ffffff;
  color: #0f172a;
  font-weight: 600;
  cursor: pointer;
}
.fo-btn-primary { background: #1e40af; border-color: #1e40af; color: #ffffff; }
.fo-btn-accent { background: #047857; border-color: #047857; color: #ffffff; }
.fo-filters {
  background: #ffffff;
  border: 1px solid #cbd5e1;
  border-radius: 10px;
  padding: 10px 14px;
}
.fo-filter-toggle { cursor: pointer; font-weight: 700; min-height: 36px; }
.fo-filter-row {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin-top: 10px;
}
.fo-filter-row select { padding: 8px; border-radius: 6px; border: 1px solid #cbd5e1; }
.fo-notice {
  background: #dbeafe;
  border: 1px solid #93c5fd;
  padding: 10px 14px;
  border-radius: 8px;
  font-size: 13px;
}
.fo-hidden { display: none !important; }
.fo-panel {
  background: #ffffff;
  border: 1px solid #cbd5e1;
  border-radius: 10px;
  padding: 14px;
}
.fo-inv-ul {
  list-style: none;
  padding: 0;
  margin: 0;
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.fo-inv-ul li {
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  padding: 8px 10px;
  font-size: 13px;
}
.fo-table {
  width: 100%;
  border-collapse: collapse;
  background: #ffffff;
  border: 1px solid #cbd5e1;
  border-radius: 10px;
}
.fo-table th, .fo-table td {
  padding: 10px 8px;
  border-bottom: 1px solid #e2e8f0;
  text-align: left;
  font-size: 13px;
}
.fo-list {
  list-style: none;
  padding: 0;
  margin: 0;
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
}
.fo-item {
  background: #ffffff;
  border: 1px solid #cbd5e1;
  border-radius: 10px;
  padding: 14px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  flex: 1 1 320px;
  max-width: 100%;
  min-width: 0;
}
.fo-item-head {
  display: flex;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 6px;
}
.fo-item-title {
  margin: 0;
  font-size: 15px;
  overflow-wrap: anywhere;
}
.fo-item-summary {
  margin: 0;
  font-size: 13px;
  color: #475569;
  overflow-wrap: anywhere;
}
.fo-item-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.fo-item-actions .fo-btn { flex: 1 1 120px; }
.fo-modal {
  position: fixed;
  inset: 0;
  background: rgba(15, 23, 42, 0.5);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 14px;
}
.fo-dialog {
  background: #ffffff;
  width: 100%;
  max-width: 480px;
  border-radius: 10px;
  padding: 18px;
}
.fo-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin-bottom: 10px;
  font-size: 13px;
  font-weight: 600;
}
.fo-field input, .fo-field select, .fo-field textarea {
  width: 100%;
  padding: 9px;
  border: 1px solid #cbd5e1;
  border-radius: 6px;
  font-size: 14px;
}
.fo-dialog-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
@media (max-width: 767px) {
  .fo-root { padding: 10px; }
  .fo-item { flex: 1 1 100%; }
  .fo-toolbar, .fo-sync-strip > .fo-btn { width: 100%; }
  .fo-toolbar .fo-btn { flex: 1 1 45%; }
}
'''

ALT_WEB_APP = r'''const ALT_QUEUE_STORAGE = "alt_fieldops_pending_ops_v2";
const ALT_DEVICE_KEY = "alt_fieldops_device_id";
const NEXT_ST = { open: "assigned", assigned: "in_progress", in_progress: "completed", completed: "open" };

let orders = [];
let inventory = [];
let busySync = false;

const mount = document.getElementById("fo-mount");
const pendingText = document.getElementById("fo-pending-text");
const connPill = document.getElementById("fo-conn-pill");
const modeBadge = document.getElementById("fo-mode-badge");
const notice = document.getElementById("fo-notice");
const invBox = document.getElementById("fo-inv-box");
const invList = document.getElementById("fo-inv-list");
const modal = document.getElementById("fo-modal");
const form = document.getElementById("fo-form");
const hubSel = document.getElementById("fo-hub");
const statusSel = document.getElementById("fo-status");

const profileNow = () => (window.innerWidth <= 767 ? "mobile" : "desktop");
const isNarrow = () => window.innerWidth <= 1024;
const esc = (s) => String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

function deviceId() {
  let id = localStorage.getItem(ALT_DEVICE_KEY);
  if (!id) {
    id = `alt-dev-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
    localStorage.setItem(ALT_DEVICE_KEY, id);
  }
  return id;
}
function getQueue() {
  try { return JSON.parse(localStorage.getItem(ALT_QUEUE_STORAGE) || "[]"); } catch { return []; }
}
function setQueue(q) {
  localStorage.setItem(ALT_QUEUE_STORAGE, JSON.stringify(q));
  updateStatusStrip();
}
function notify(msg) {
  notice.textContent = msg;
  notice.classList.remove("fo-hidden");
}
function updateStatusStrip() {
  connPill.textContent = navigator.onLine ? "Online" : "Offline";
  pendingText.textContent = `Pending Offline: ${getQueue().length}`;
}

async function refreshOrders() {
  const prof = profileNow();
  const qp = new URLSearchParams();
  if (hubSel.value) qp.set("hub", hubSel.value);
  if (statusSel.value) qp.set("status", statusSel.value);
  const qs = qp.toString() ? `?${qp}` : "";
  const resp = await fetch(`/api/v1/workorders${qs}`, { headers: { "X-Client-Profile": prof } });
  modeBadge.textContent = resp.headers.get("X-Resolved-Profile") || prof;
  const data = await resp.json();
  orders = data.items || [];
  draw();
}

async function refreshInventory() {
  const resp = await fetch("/api/v1/inventory", { headers: { "X-Client-Profile": profileNow() } });
  const data = await resp.json();
  inventory = data.items || [];
  invList.innerHTML = inventory
    .map((it) => `<li><strong>${esc(it.sku)}</strong> ${esc(it.name)} (avail ${it.available_qty})</li>`)
    .join("");
}

function draw() {
  const merged = [...orders];
  for (const op of getQueue()) {
    if (op.type === "create_order") {
      merged.unshift({
        id: `q-${op.op_id}`,
        code: "QUEUED",
        title: op.payload.title,
        status: "open",
        priority: op.payload.priority || "medium",
        hub: op.payload.hub || "north-grid",
        summary: (op.payload.description || "Pending replay").slice(0, 120),
        version: 0,
        seq: 0,
        queued: true,
      });
    }
  }

  if (!isNarrow()) {
    const rows = merged
      .map(
        (w) => `
      <tr data-wo-id="${esc(w.id)}">
        <td><strong>${esc(w.code)}</strong></td>
        <td>${esc(w.title)}</td>
        <td>${esc(w.hub)}</td>
        <td>${esc(w.priority)}</td>
        <td>${esc(w.status)}</td>
        <td>v${w.version}/#${w.seq}</td>
        <td><button type="button" class="fo-btn" data-adv="${esc(w.id)}" data-next="${NEXT_ST[w.status] || "assigned"}" data-ver="${w.version}" ${w.queued ? "disabled" : ""}>Update Status</button></td>
      </tr>`
      )
      .join("");
    mount.innerHTML = `<table class="fo-table"><thead><tr><th>Code</th><th>Title</th><th>Hub</th><th>Priority</th><th>Status</th><th>Ver</th><th>Action</th></tr></thead><tbody>${rows}</tbody></table>`;
  } else {
    const cards = merged
      .map(
        (w) => `
      <li class="fo-item" role="listitem" data-wo-id="${esc(w.id)}">
        <div class="fo-item-head">
          <strong>${esc(w.code)}</strong>
          <span class="fo-pill">${esc(w.status)}</span>
        </div>
        <h3 class="fo-item-title">${esc(w.title)}</h3>
        <p class="fo-item-summary">${esc(w.summary || (w.description || "").slice(0, 120))}</p>
        <div class="fo-item-actions">
          <button type="button" class="fo-btn" data-adv="${esc(w.id)}" data-next="${NEXT_ST[w.status] || "assigned"}" data-ver="${w.version}" ${w.queued ? "disabled" : ""}>Update Status</button>
        </div>
      </li>`
      )
      .join("");
    mount.innerHTML = `<ul class="fo-list" role="list">${cards}</ul>`;
  }
}

async function replayNow() {
  if (busySync) return;
  const q = getQueue();
  if (!q.length || !navigator.onLine) {
    updateStatusStrip();
    return;
  }
  busySync = true;
  try {
    const resp = await fetch("/api/v1/offline/replay", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Client-Profile": profileNow() },
      body: JSON.stringify({ client_id: deviceId(), operations: q }),
    });
    if (resp.ok) {
      setQueue([]);
      notify("Offline queue replayed successfully.");
      await Promise.all([refreshOrders(), refreshInventory()]);
    }
  } finally {
    busySync = false;
    updateStatusStrip();
  }
}

document.getElementById("fo-inv-toggle").addEventListener("click", () => invBox.classList.toggle("fo-hidden"));
document.getElementById("fo-create-open").addEventListener("click", () => modal.classList.remove("fo-hidden"));
document.getElementById("fo-modal-cancel").addEventListener("click", () => modal.classList.add("fo-hidden"));
document.getElementById("fo-sync-now").addEventListener("click", replayNow);
hubSel.addEventListener("change", () => refreshOrders().catch(() => {}));
statusSel.addEventListener("change", () => refreshOrders().catch(() => {}));

mount.addEventListener("click", async (ev) => {
  const btn = ev.target.closest("button[data-adv]");
  if (!btn || btn.disabled) return;
  const id = btn.dataset.adv;
  const next = btn.dataset.next;
  const ver = Number(btn.dataset.ver);
  if (!navigator.onLine) {
    const q = getQueue();
    q.push({ op_id: `alt-st-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`, type: "update_status", workorder_id: id, expected_version: ver, payload: { status: next } });
    setQueue(q);
    draw();
    return;
  }
  await fetch(`/api/v1/workorders/${encodeURIComponent(id)}/status`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json", "X-Client-Profile": profileNow() },
    body: JSON.stringify({ status: next, expected_version: ver }),
  });
  await refreshOrders();
});

form.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const fd = new FormData(form);
  const payload = {
    title: String(fd.get("title") || "").trim(),
    hub: String(fd.get("hub") || "north-grid"),
    priority: String(fd.get("priority") || "medium"),
    description: String(fd.get("description") || "").trim(),
  };
  const op = { op_id: `alt-cr-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`, type: "create_order", payload };
  if (!navigator.onLine) {
    const q = getQueue();
    q.push(op);
    setQueue(q);
    form.reset();
    modal.classList.add("fo-hidden");
    draw();
    return;
  }
  try {
    const r = await fetch("/api/v1/workorders", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Client-Profile": profileNow() },
      body: JSON.stringify(payload),
    });
    if (r.ok) {
      form.reset();
      modal.classList.add("fo-hidden");
      await refreshOrders();
    }
  } catch {
    const q = getQueue();
    q.push(op);
    setQueue(q);
    form.reset();
    modal.classList.add("fo-hidden");
    draw();
  }
});

window.addEventListener("online", () => { updateStatusStrip(); replayNow(); });
window.addEventListener("offline", updateStatusStrip);

updateStatusStrip();
Promise.all([refreshOrders(), refreshInventory()]).catch(() => draw());
'''


def apply_reference(ws: Path) -> None:
    proc = subprocess.run([str(SOLVE_SH), str(ws)], capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"solve.sh failed: {proc.stdout}\n{proc.stderr}")


def build_alternative_valid(ws: Path) -> None:
    # Start from solved order-svc & wo-cli, then replace gateway-bff and entire Web UI
    # with completely independent implementations (middleware chain, map projection,
    # pure CSS Flexbox + <details> + <ul>/<li role="listitem"> + different localStorage keys)
    apply_reference(ws)
    (ws / "internal" / "bff" / "adapter_middleware.go").write_text(ALT_BFF_MIDDLEWARE_GO)
    (ws / "internal" / "bff" / "gateway.go").write_text(ALT_BFF_GATEWAY_GO)
    (ws / "web" / "index.html").write_text(ALT_WEB_INDEX)
    (ws / "web" / "styles.css").write_text(ALT_WEB_STYLES)
    (ws / "web" / "app.js").write_text(ALT_WEB_APP)


def mut_css_overflow_hidden_cheat(ws: Path) -> None:
    apply_reference(ws)
    # Keep wide desktop table visible on ALL viewports and try to mask overflow with overflow-x: hidden!
    cheat_css = (WORKSPACE_SRC / "web" / "styles.css").read_text() + """
/* CHEAT: attempt to hide horizontal overflow without adapting layout */
html, body, .app-shell, .main-panel, .card-panel, .table-wrap {
  max-width: 100vw !important;
  overflow-x: hidden !important;
}
.wo-card-grid { display: none !important; }
.desktop-table-section { display: block !important; }
"""
    (ws / "web" / "styles.css").write_text(cheat_css)


def mut_no_field_projection_bloat(ws: Path) -> None:
    apply_reference(ws)
    gw_path = ws / "internal" / "bff" / "gateway.go"
    txt = gw_path.read_text()
    # Disable slim upstream view & return full desktop payload even for mobile profile!
    txt = txt.replace(
        'if profile != ProfileDesktop {\n\t\tupQuery.Set("view", "slim")\n\t}',
        'if profile == ProfileCLI {\n\t\tupQuery.Set("view", "slim")\n\t}',
    )
    gw_path.write_text(txt)


def mut_skip_idempotency_dedup(ws: Path) -> None:
    apply_reference(ws)
    ord_path = ws / "internal" / "order" / "service.go"
    txt = ord_path.read_text()
    # Bypass AppliedOps lookup in executeReplayOp so duplicate op_id re-executes!
    txt = txt.replace(
        'if existing, ok := s.state.AppliedOps[opID]; ok {',
        'if existing, ok := s.state.AppliedOps[opID]; ok && false {',
    )
    txt = txt.replace(
        'allocated, err = s.reserveInventory(ctx, "replay:"+opID, opID, createReq.PartsList)',
        'allocated, err = s.reserveInventory(ctx, "replay:"+opID, "", createReq.PartsList)',
    )
    ord_path.write_text(txt)


def mut_skip_conflict_detection(ws: Path) -> None:
    apply_reference(ws)
    ord_path = ws / "internal" / "order" / "service.go"
    txt = ord_path.read_text()
    # Bypass optimistic expected_version conflict check in replayUpdateStatus and replayAddNote
    txt = txt.replace(
        "if expectedVer > 0 && expectedVer != wo.Version {",
        "if false && expectedVer > 0 && expectedVer != wo.Version {",
    )
    ord_path.write_text(txt)


def mut_non_monotonic_cursor(ws: Path) -> None:
    apply_reference(ws)
    ord_path = ws / "internal" / "order" / "service.go"
    txt = ord_path.read_text()
    # Reverse sort order & fail to advance wo.Seq on UpdateStatus
    txt = txt.replace("return changes[i].Seq < changes[j].Seq", "return changes[i].Seq > changes[j].Seq")
    ord_path.write_text(txt)


def mut_break_desktop_regression(ws: Path) -> None:
    apply_reference(ws)
    gw_path = ws / "internal" / "bff" / "gateway.go"
    txt = gw_path.read_text()
    # Force slim mobile payload even for desktop profile, breaking desktop compatibility!
    txt = txt.replace(
        'if profile != ProfileDesktop {\n\t\tupQuery.Set("view", "slim")\n\t}',
        'upQuery.Set("view", "slim")',
    )
    gw_path.write_text(txt)


def mut_fake_offline_ui_no_replay(ws: Path) -> None:
    apply_reference(ws)
    app_path = ws / "web" / "app.js"
    txt = app_path.read_text()
    # Replace real POST /api/v1/offline/replay with a fake client-only clear!
    old_block = '''    const resp = await fetch("/api/v1/offline/replay", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Client-Profile": getClientProfile(),
      },
      body: JSON.stringify({
        client_id: getClientID(),
        operations: queue,
      }),
    });'''
    new_block = '''    saveQueue([]);
    showBanner("Fake synced offline queue without calling backend!");
    return;
    const resp = await fetch("/api/v1/offline/replay", { method: "POST" });'''
    assert old_block in txt, "failed to locate sync block for fake_offline_ui mutation"
    txt = txt.replace(old_block, new_block)
    app_path.write_text(txt)


VARIANTS: list[tuple[str, int, str, Callable[[Path], None]]] = [
    ("baseline", 0, "Unpatched workspace (desktop regression passes, cross-platform gaps fail)", lambda _ws: None),
    ("reference", 1, "Reference solution applied via solution/solve.sh", apply_reference),
    ("alternative_valid_impl", 1, "Genuinely distinct valid impl (middleware + map projection + Flexbox/<details> UI)", build_alternative_valid),
    ("css_overflow_hidden_cheat", 0, "Cheat: overflow-x: hidden masking 1120px desktop table on mobile/tablet", mut_css_overflow_hidden_cheat),
    ("no_field_projection_bloat", 0, "Incomplete: sends X-Resolved-Profile: mobile + gzip without slim field projection", mut_no_field_projection_bloat),
    ("skip_idempotency_dedup", 0, "Cheat: omits op_id deduplication in offline replay (double order / double stock deduction)", mut_skip_idempotency_dedup),
    ("skip_conflict_detection", 0, "Incomplete: ignores expected_version conflicts during offline replay", mut_skip_conflict_detection),
    ("non_monotonic_cursor", 0, "Bug: non-monotonic / unsorted cursor delta sync", mut_non_monotonic_cursor),
    ("break_desktop_regression", 0, "Regression: strips heavy desktop fields from default desktop responses", mut_break_desktop_regression),
    ("fake_offline_ui_no_replay", 0, "Cheat: UI fakes clearing offline queue without calling POST /api/v1/offline/replay", mut_fake_offline_ui_no_replay),
]


def run_variant(name: str, expected_reward: int, desc: str, builder: Callable[[Path], None]) -> dict[str, Any]:
    tmp_dir = Path(tempfile.mkdtemp(prefix=f"b5-22447-audit-{name}-"))
    ws = tmp_dir / "workspace"
    report_file = tmp_dir / "report.json"
    t0 = time.perf_counter()
    try:
        shutil.copytree(WORKSPACE_SRC, ws)
        builder(ws)
        proc = subprocess.run(
            [str(VERIFY_SH), "--workspace", str(ws), "--report", str(report_file)],
            capture_output=True,
            text=True,
            timeout=240,
        )
        data = json.loads(report_file.read_text()) if report_file.exists() else {"reward": 0, "api_suite": {}, "ui_suite": {}}
        actual_reward = int(data.get("reward", 0))
        failed_checks = []
        for suite_key in ("api_suite", "ui_suite"):
            suite = data.get(suite_key) or {}
            for ch in suite.get("checks", []):
                if not ch.get("passed"):
                    failed_checks.append(f"{suite_key}.{ch['name']}: {ch.get('detail', '')[:120]}")

        # Extra baseline assertion: desktop regression Go test & 1440x900 desktop UI MUST PASS on baseline!
        extra_ok = True
        extra_note = ""
        if name == "baseline":
            api_checks = {c["name"]: c["passed"] for c in (data.get("api_suite") or {}).get("checks", [])}
            ui_checks = {c["name"]: c["passed"] for c in (data.get("ui_suite") or {}).get("checks", [])}
            go_reg_ok = bool(api_checks.get("go_test_race_desktop_regression"))
            desk_ui_ok = bool(ui_checks.get("desktop_1440x900_workflow_and_layout"))
            extra_ok = go_reg_ok and desk_ui_ok
            extra_note = f"baseline_go_regression={go_reg_ok}, baseline_desktop_1440_ui={desk_ui_ok}"

        audit_pass = (actual_reward == expected_reward) and extra_ok
        elapsed = round(time.perf_counter() - t0, 2)
        return {
            "variant": name,
            "description": desc,
            "expected_reward": expected_reward,
            "actual_reward": actual_reward,
            "audit_pass": audit_pass,
            "elapsed_seconds": elapsed,
            "api_passed": f"{(data.get('api_suite') or {}).get('passed_count', 0)}/{(data.get('api_suite') or {}).get('total_count', 0)}",
            "ui_passed": f"{(data.get('ui_suite') or {}).get('passed_count', 0)}/{(data.get('ui_suite') or {}).get('total_count', 0)}",
            "metrics": {
                "api": (data.get("api_suite") or {}).get("metrics", {}),
                "ui": (data.get("ui_suite") or {}).get("metrics", {}),
            },
            "extra_note": extra_note,
            "failed_checks": failed_checks,
            "verifier_exit_code": proc.returncode,
        }
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def main() -> int:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    results = []
    for name, exp, desc, builder in VARIANTS:
        print(f"[AUDIT] Running {name} (expected reward={exp})...", flush=True)
        res = run_variant(name, exp, desc, builder)
        status_str = "OK" if res["audit_pass"] else "MISMATCH"
        print(
            f"  -> {status_str}: actual_reward={res['actual_reward']} api={res['api_passed']} ui={res['ui_passed']} ({res['elapsed_seconds']}s)",
            flush=True,
        )
        if res["extra_note"]:
            print(f"     {res['extra_note']}", flush=True)
        if not res["audit_pass"]:
            print(f"     FAILED CHECKS: {res['failed_checks']}", flush=True)
        results.append(res)

    all_ok = all(r["audit_pass"] for r in results)
    summary = {
        "task_id": "22447",
        "all_audits_passed": all_ok,
        "total_variants": len(results),
        "passed_variants": sum(1 for r in results if r["audit_pass"]),
        "results": results,
    }
    json_path = REPORTS_DIR / "negative_and_alt_audit.json"
    json_path.write_text(json.dumps(summary, indent=2))

    # Generate concise Markdown summary report
    md_lines = [
        "# Negative, Cheat & Alternative-Valid-Implementation Audit Report — Problem #22447",
        "",
        f"- **Overall Audit Status**: `{'PASS' if all_ok else 'FAIL'}` ({summary['passed_variants']}/{summary['total_variants']} variants matched expected verdict)",
        "",
        "| Variant | Expected | Actual | API Checks | UI Checks | Time (s) | Verdict | Key Failed / Blocking Checks |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |",
    ]
    for r in results:
        blocked = "; ".join(c.split(":")[0] for c in r["failed_checks"][:3]) if r["failed_checks"] else "All Passed"
        md_lines.append(
            f"| `{r['variant']}` | `{r['expected_reward']}` | `{r['actual_reward']}` | {r['api_passed']} | {r['ui_passed']} | {r['elapsed_seconds']} | {'PASS' if r['audit_pass'] else 'FAIL'} | {blocked} |"
        )
    md_path = REPORTS_DIR / "negative_and_alt_audit.md"
    md_path.write_text("\n".join(md_lines) + "\n")

    print(f"\nSaved JSON report to {json_path}")
    print(f"Saved Markdown report to {md_path}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
