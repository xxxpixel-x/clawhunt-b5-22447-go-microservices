package bff

import (
	"bytes"
	"encoding/json"
	"io"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"time"

	"fieldops-platform/internal/domain"
)

type Gateway struct {
	orderURL     string
	inventoryURL string
	webDir       string
	client       *http.Client
}

func NewGateway(orderURL, inventoryURL, webDir string) *Gateway {
	tr := &http.Transport{
		MaxIdleConns:        256,
		MaxIdleConnsPerHost: 128,
		IdleConnTimeout:     60 * time.Second,
	}
	return &Gateway{
		orderURL:     strings.TrimRight(orderURL, "/"),
		inventoryURL: strings.TrimRight(inventoryURL, "/"),
		webDir:       webDir,
		client: &http.Client{
			Timeout:   8 * time.Second,
			Transport: tr,
		},
	}
}

func (g *Gateway) Handler() http.Handler {
	mux := http.NewServeMux()

	mux.HandleFunc("GET /api/v1/health", g.handleHealth)
	mux.HandleFunc("GET /api/v1/workorders", g.handleListWorkOrders)
	mux.HandleFunc("GET /api/v1/workorders/{id}", g.handleGetWorkOrder)
	mux.HandleFunc("POST /api/v1/workorders", g.handleCreateWorkOrder)
	mux.HandleFunc("PATCH /api/v1/workorders/{id}/status", g.handleUpdateStatus)
	mux.HandleFunc("POST /api/v1/workorders/{id}/notes", g.handleAddNote)
	mux.HandleFunc("GET /api/v1/inventory", g.handleListInventory)

	// Static desktop web assets
	fileServer := http.FileServer(http.Dir(g.webDir))
	mux.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) {
		if strings.HasPrefix(r.URL.Path, "/api/") {
			writeJSON(w, http.StatusNotFound, domain.ErrorResponse{
				Error:   "not_found",
				Message: "endpoint not found",
			})
			return
		}
		if r.URL.Path == "/" || r.URL.Path == "/index.html" {
			indexPath := filepath.Join(g.webDir, "index.html")
			if _, err := os.Stat(indexPath); err == nil {
				http.ServeFile(w, r, indexPath)
				return
			}
		}
		fileServer.ServeHTTP(w, r)
	})

	return mux
}

func (g *Gateway) handleHealth(w http.ResponseWriter, r *http.Request) {
	orderOK := g.ping(r, g.orderURL+"/healthz")
	invOK := g.ping(r, g.inventoryURL+"/healthz")

	deps := map[string]string{
		"order":     "down",
		"inventory": "down",
	}
	if orderOK {
		deps["order"] = "ok"
	}
	if invOK {
		deps["inventory"] = "ok"
	}
	status := http.StatusOK
	overall := "ok"
	if !orderOK || !invOK {
		status = http.StatusServiceUnavailable
		overall = "degraded"
	}
	writeJSON(w, status, map[string]any{
		"status":       overall,
		"service":      "gateway-bff",
		"dependencies": deps,
	})
}

func (g *Gateway) ping(r *http.Request, target string) bool {
	req, err := http.NewRequestWithContext(r.Context(), http.MethodGet, target, nil)
	if err != nil {
		return false
	}
	resp, err := g.client.Do(req)
	if err != nil {
		return false
	}
	defer resp.Body.Close()
	_, _ = io.Copy(io.Discard, resp.Body)
	return resp.StatusCode == http.StatusOK
}

func (g *Gateway) handleListWorkOrders(w http.ResponseWriter, r *http.Request) {
	target := g.orderURL + "/internal/v1/workorders"
	if q := r.URL.RawQuery; q != "" {
		target += "?" + q
	}
	g.proxyRaw(w, r, http.MethodGet, target, nil)
}

func (g *Gateway) handleGetWorkOrder(w http.ResponseWriter, r *http.Request) {
	id := url.PathEscape(r.PathValue("id"))
	g.proxyRaw(w, r, http.MethodGet, g.orderURL+"/internal/v1/workorders/"+id, nil)
}

func (g *Gateway) handleCreateWorkOrder(w http.ResponseWriter, r *http.Request) {
	body, err := io.ReadAll(r.Body)
	if err != nil {
		writeJSON(w, http.StatusBadRequest, domain.ErrorResponse{Error: "bad_request", Message: "failed to read body"})
		return
	}
	g.proxyRaw(w, r, http.MethodPost, g.orderURL+"/internal/v1/workorders", body)
}

func (g *Gateway) handleUpdateStatus(w http.ResponseWriter, r *http.Request) {
	id := url.PathEscape(r.PathValue("id"))
	body, err := io.ReadAll(r.Body)
	if err != nil {
		writeJSON(w, http.StatusBadRequest, domain.ErrorResponse{Error: "bad_request", Message: "failed to read body"})
		return
	}
	g.proxyRaw(w, r, http.MethodPatch, g.orderURL+"/internal/v1/workorders/"+id+"/status", body)
}

func (g *Gateway) handleAddNote(w http.ResponseWriter, r *http.Request) {
	id := url.PathEscape(r.PathValue("id"))
	body, err := io.ReadAll(r.Body)
	if err != nil {
		writeJSON(w, http.StatusBadRequest, domain.ErrorResponse{Error: "bad_request", Message: "failed to read body"})
		return
	}
	g.proxyRaw(w, r, http.MethodPost, g.orderURL+"/internal/v1/workorders/"+id+"/notes", body)
}

func (g *Gateway) handleListInventory(w http.ResponseWriter, r *http.Request) {
	target := g.inventoryURL + "/internal/v1/items"
	if q := r.URL.RawQuery; q != "" {
		target += "?" + q
	}
	g.proxyRaw(w, r, http.MethodGet, target, nil)
}

func (g *Gateway) proxyRaw(w http.ResponseWriter, r *http.Request, method, target string, body []byte) {
	var bodyReader io.Reader
	if body != nil {
		bodyReader = bytes.NewReader(body)
	}
	req, err := http.NewRequestWithContext(r.Context(), method, target, bodyReader)
	if err != nil {
		writeJSON(w, http.StatusBadGateway, domain.ErrorResponse{Error: "bad_gateway", Message: err.Error()})
		return
	}
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	if idem := r.Header.Get("Idempotency-Key"); idem != "" {
		req.Header.Set("Idempotency-Key", idem)
	}
	resp, err := g.client.Do(req)
	if err != nil {
		writeJSON(w, http.StatusBadGateway, domain.ErrorResponse{Error: "bad_gateway", Message: err.Error()})
		return
	}
	defer resp.Body.Close()

	payload, err := io.ReadAll(resp.Body)
	if err != nil {
		writeJSON(w, http.StatusBadGateway, domain.ErrorResponse{Error: "bad_gateway", Message: err.Error()})
		return
	}
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(resp.StatusCode)
	_, _ = w.Write(payload)
}

func writeJSON(w http.ResponseWriter, status int, payload any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(payload)
}
