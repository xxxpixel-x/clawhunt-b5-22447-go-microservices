package order

import (
	"encoding/json"
	"errors"
	"net/http"
	"strconv"
	"strings"

	"fieldops-platform/internal/domain"
)

func NewHandler(svc *Service) http.Handler {
	mux := http.NewServeMux()

	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, r *http.Request) {
		count, seq := svc.Stats()
		writeJSON(w, http.StatusOK, map[string]any{
			"status":       "ok",
			"service":      "order-svc",
			"orders_count": count,
			"server_seq":   seq,
		})
	})

	mux.HandleFunc("GET /internal/v1/workorders", func(w http.ResponseWriter, r *http.Request) {
		q := r.URL.Query()
		limit := parseIntParam(q.Get("limit"), 0)
		offset := parseIntParam(q.Get("offset"), 0)
		items, total, serverSeq := svc.ListWorkOrders(q.Get("status"), q.Get("hub"), q.Get("priority"), limit, offset)
		writeJSON(w, http.StatusOK, domain.WorkOrderListResponse{
			Items:     items,
			Total:     total,
			ServerSeq: serverSeq,
		})
	})

	mux.HandleFunc("GET /internal/v1/workorders/{id}", func(w http.ResponseWriter, r *http.Request) {
		wo, err := svc.GetWorkOrder(r.PathValue("id"))
		if err != nil {
			if errors.Is(err, ErrNotFound) {
				writeJSON(w, http.StatusNotFound, domain.ErrorResponse{Error: "not_found", Message: "workorder not found"})
				return
			}
			writeJSON(w, http.StatusInternalServerError, domain.ErrorResponse{Error: "internal_error", Message: err.Error()})
			return
		}
		writeJSON(w, http.StatusOK, wo)
	})

	mux.HandleFunc("POST /internal/v1/workorders", func(w http.ResponseWriter, r *http.Request) {
		var req domain.CreateWorkOrderRequest
		if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
			writeJSON(w, http.StatusBadRequest, domain.ErrorResponse{Error: "bad_request", Message: "invalid json body"})
			return
		}
		if hdrKey := strings.TrimSpace(r.Header.Get("Idempotency-Key")); hdrKey != "" && strings.TrimSpace(req.IdempotencyKey) == "" {
			req.IdempotencyKey = hdrKey
		}
		wo, err := svc.CreateWorkOrder(r.Context(), req)
		if err != nil {
			writeServiceError(w, err)
			return
		}
		writeJSON(w, http.StatusCreated, wo)
	})

	mux.HandleFunc("PATCH /internal/v1/workorders/{id}/status", func(w http.ResponseWriter, r *http.Request) {
		var req domain.UpdateStatusRequest
		if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
			writeJSON(w, http.StatusBadRequest, domain.ErrorResponse{Error: "bad_request", Message: "invalid json body"})
			return
		}
		wo, err := svc.UpdateStatus(r.PathValue("id"), req)
		if err != nil {
			writeServiceError(w, err)
			return
		}
		writeJSON(w, http.StatusOK, wo)
	})

	mux.HandleFunc("POST /internal/v1/workorders/{id}/notes", func(w http.ResponseWriter, r *http.Request) {
		var req domain.AddNoteRequest
		if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
			writeJSON(w, http.StatusBadRequest, domain.ErrorResponse{Error: "bad_request", Message: "invalid json body"})
			return
		}
		wo, err := svc.AddNote(r.PathValue("id"), req)
		if err != nil {
			writeServiceError(w, err)
			return
		}
		writeJSON(w, http.StatusOK, wo)
	})

	return mux
}

func writeServiceError(w http.ResponseWriter, err error) {
	var conflictErr *VersionConflictError
	switch {
	case errors.As(err, &conflictErr):
		writeJSON(w, http.StatusConflict, domain.ErrorResponse{
			Error:         "version_conflict",
			Message:       conflictErr.Error(),
			ServerVersion: conflictErr.ServerVersion,
		})
	case errors.Is(err, ErrInvalidRequest):
		writeJSON(w, http.StatusBadRequest, domain.ErrorResponse{Error: "bad_request", Message: err.Error()})
	case errors.Is(err, ErrNotFound):
		writeJSON(w, http.StatusNotFound, domain.ErrorResponse{Error: "not_found", Message: err.Error()})
	case errors.Is(err, ErrInsufficientStock):
		writeJSON(w, http.StatusConflict, domain.ErrorResponse{Error: "insufficient_stock", Message: err.Error()})
	default:
		writeJSON(w, http.StatusInternalServerError, domain.ErrorResponse{Error: "internal_error", Message: err.Error()})
	}
}

func parseIntParam(raw string, fallback int) int {
	raw = strings.TrimSpace(raw)
	if raw == "" {
		return fallback
	}
	v, err := strconv.Atoi(raw)
	if err != nil {
		return fallback
	}
	return v
}

func writeJSON(w http.ResponseWriter, status int, payload any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(payload)
}
