package inventory

import (
	"encoding/json"
	"errors"
	"net/http"
	"strings"

	"fieldops-platform/internal/domain"
)

func NewHandler(svc *Service) http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, http.StatusOK, map[string]any{
			"status":      "ok",
			"service":     "inventory-svc",
			"items_count": svc.Count(),
		})
	})

	mux.HandleFunc("GET /internal/v1/items", func(w http.ResponseWriter, r *http.Request) {
		q := r.URL.Query()
		items := svc.ListItems(q.Get("hub"), q.Get("category"), q.Get("sku"))
		writeJSON(w, http.StatusOK, domain.InventoryListResponse{
			Items: items,
			Total: len(items),
		})
	})

	mux.HandleFunc("GET /internal/v1/items/{sku}", func(w http.ResponseWriter, r *http.Request) {
		sku := r.PathValue("sku")
		item, err := svc.GetItem(sku)
		if err != nil {
			if errors.Is(err, ErrNotFound) {
				writeJSON(w, http.StatusNotFound, domain.ErrorResponse{Error: "not_found", Message: "sku not found"})
				return
			}
			writeJSON(w, http.StatusInternalServerError, domain.ErrorResponse{Error: "internal_error", Message: err.Error()})
			return
		}
		writeJSON(w, http.StatusOK, item)
	})

	mux.HandleFunc("POST /internal/v1/reservations", func(w http.ResponseWriter, r *http.Request) {
		var req domain.ReservationRequest
		if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
			writeJSON(w, http.StatusBadRequest, domain.ErrorResponse{Error: "bad_request", Message: "invalid json body"})
			return
		}
		if hdrKey := strings.TrimSpace(r.Header.Get("Idempotency-Key")); hdrKey != "" && strings.TrimSpace(req.IdempotencyKey) == "" {
			req.IdempotencyKey = hdrKey
		}

		res, replayed, err := svc.Reserve(req)
		if err != nil {
			switch {
			case errors.Is(err, ErrInvalidRequest):
				writeJSON(w, http.StatusBadRequest, domain.ErrorResponse{Error: "bad_request", Message: err.Error()})
			case errors.Is(err, ErrNotFound):
				writeJSON(w, http.StatusNotFound, domain.ErrorResponse{Error: "not_found", Message: err.Error()})
			case errors.Is(err, ErrInsufficientStock):
				writeJSON(w, http.StatusConflict, domain.ErrorResponse{Error: "insufficient_stock", Message: err.Error()})
			default:
				writeJSON(w, http.StatusInternalServerError, domain.ErrorResponse{Error: "internal_error", Message: err.Error()})
			}
			return
		}
		status := http.StatusCreated
		if replayed {
			status = http.StatusOK
		}
		writeJSON(w, status, res)
	})

	mux.HandleFunc("POST /internal/v1/reservations/{id}/release", func(w http.ResponseWriter, r *http.Request) {
		id := r.PathValue("id")
		res, err := svc.Release(id)
		if err != nil {
			if errors.Is(err, ErrNotFound) {
				writeJSON(w, http.StatusNotFound, domain.ErrorResponse{Error: "not_found", Message: "reservation not found"})
				return
			}
			writeJSON(w, http.StatusInternalServerError, domain.ErrorResponse{Error: "internal_error", Message: err.Error()})
			return
		}
		writeJSON(w, http.StatusOK, res)
	})

	return mux
}

func writeJSON(w http.ResponseWriter, status int, payload any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(payload)
}
