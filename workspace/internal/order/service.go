package order

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"sort"
	"strings"
	"sync"
	"time"

	"fieldops-platform/internal/domain"
	"fieldops-platform/internal/store"
)

var (
	ErrNotFound          = errors.New("not found")
	ErrInvalidRequest    = errors.New("invalid request")
	ErrInsufficientStock = errors.New("insufficient stock")
)

type VersionConflictError struct {
	ServerVersion int
}

func (e *VersionConflictError) Error() string {
	return fmt.Sprintf("version conflict: server_version=%d", e.ServerVersion)
}

type persistedState struct {
	Orders       map[string]*domain.WorkOrder `json:"orders"`
	ServerSeq    int64                        `json:"server_seq"`
	NextOrderNum int                          `json:"next_order_num"`
}

type Service struct {
	mu           sync.RWMutex
	store        *store.JSONStore
	inventoryURL string
	httpClient   *http.Client
	state        persistedState
}

func NewService(dataDir, seedFile, inventoryURL string) (*Service, error) {
	js, err := store.NewJSONStore(dataDir, "order")
	if err != nil {
		return nil, err
	}
	svc := &Service{
		store:        js,
		inventoryURL: strings.TrimRight(inventoryURL, "/"),
		httpClient:   &http.Client{Timeout: 5 * time.Second},
		state: persistedState{
			Orders:       make(map[string]*domain.WorkOrder),
			ServerSeq:    0,
			NextOrderNum: 1049,
		},
	}

	if js.Exists() {
		if err := js.Load(&svc.state); err != nil {
			return nil, fmt.Errorf("load order snapshot: %w", err)
		}
		if svc.state.Orders == nil {
			svc.state.Orders = make(map[string]*domain.WorkOrder)
		}
		if svc.state.NextOrderNum < 1049 {
			svc.state.NextOrderNum = 1049
		}
		return svc, nil
	}

	raw, err := os.ReadFile(seedFile)
	if err != nil {
		return nil, fmt.Errorf("read seed workorders %s: %w", seedFile, err)
	}
	var seedOrders []domain.WorkOrder
	if err := json.Unmarshal(raw, &seedOrders); err != nil {
		return nil, fmt.Errorf("unmarshal seed workorders: %w", err)
	}
	var maxSeq int64
	for i := range seedOrders {
		wo := seedOrders[i]
		if wo.Seq > maxSeq {
			maxSeq = wo.Seq
		}
		svc.state.Orders[wo.ID] = &wo
	}
	svc.state.ServerSeq = maxSeq
	svc.state.NextOrderNum = 1000 + len(seedOrders) + 1
	if err := js.Save(&svc.state, "seed", "order", fmt.Sprintf("seeded %d workorders", len(seedOrders))); err != nil {
		return nil, fmt.Errorf("persist seed workorders: %w", err)
	}
	return svc, nil
}

func (s *Service) Stats() (int, int64) {
	s.mu.RLock()
	defer s.mu.RUnlock()
	return len(s.state.Orders), s.state.ServerSeq
}

func (s *Service) ListWorkOrders(status, hub, priority string, limit, offset int) ([]domain.WorkOrder, int, int64) {
	s.mu.RLock()
	defer s.mu.RUnlock()

	status = strings.TrimSpace(status)
	hub = strings.TrimSpace(hub)
	priority = strings.TrimSpace(priority)

	matched := make([]domain.WorkOrder, 0, len(s.state.Orders))
	for _, wo := range s.state.Orders {
		if status != "" && wo.Status != status {
			continue
		}
		if hub != "" && wo.Hub != hub {
			continue
		}
		if priority != "" && wo.Priority != priority {
			continue
		}
		matched = append(matched, cloneWorkOrder(*wo))
	}
	sort.Slice(matched, func(i, j int) bool {
		return matched[i].Code < matched[j].Code
	})

	total := len(matched)
	if offset < 0 {
		offset = 0
	}
	if offset >= total {
		return []domain.WorkOrder{}, total, s.state.ServerSeq
	}
	end := total
	if limit > 0 && offset+limit < end {
		end = offset + limit
	}
	return matched[offset:end], total, s.state.ServerSeq
}

func (s *Service) GetWorkOrder(id string) (domain.WorkOrder, error) {
	s.mu.RLock()
	defer s.mu.RUnlock()

	wo, ok := s.state.Orders[id]
	if !ok {
		return domain.WorkOrder{}, ErrNotFound
	}
	return cloneWorkOrder(*wo), nil
}

func (s *Service) reserveInventory(ctx context.Context, woID, idemKey string, parts []domain.PartAllocation) ([]domain.PartAllocation, error) {
	if len(parts) == 0 {
		return []domain.PartAllocation{}, nil
	}
	if s.inventoryURL == "" {
		return parts, nil
	}
	reqItems := make([]domain.ReservationItem, 0, len(parts))
	for _, p := range parts {
		if strings.TrimSpace(p.SKU) == "" || p.Qty <= 0 {
			return nil, fmt.Errorf("%w: invalid part allocation", ErrInvalidRequest)
		}
		reqItems = append(reqItems, domain.ReservationItem{SKU: p.SKU, Qty: p.Qty})
	}
	body, err := json.Marshal(domain.ReservationRequest{
		WorkOrderID:    woID,
		IdempotencyKey: idemKey,
		Items:          reqItems,
	})
	if err != nil {
		return nil, err
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, s.inventoryURL+"/internal/v1/reservations", bytes.NewReader(body))
	if err != nil {
		return nil, err
	}
	req.Header.Set("Content-Type", "application/json")
	if idemKey != "" {
		req.Header.Set("Idempotency-Key", idemKey)
	}
	resp, err := s.httpClient.Do(req)
	if err != nil {
		return nil, fmt.Errorf("inventory reservation call failed: %w", err)
	}
	defer resp.Body.Close()

	respBytes, _ := io.ReadAll(resp.Body)
	if resp.StatusCode == http.StatusConflict {
		return nil, fmt.Errorf("%w: %s", ErrInsufficientStock, strings.TrimSpace(string(respBytes)))
	}
	if resp.StatusCode == http.StatusBadRequest || resp.StatusCode == http.StatusNotFound {
		return nil, fmt.Errorf("%w: %s", ErrInvalidRequest, strings.TrimSpace(string(respBytes)))
	}
	if resp.StatusCode != http.StatusCreated && resp.StatusCode != http.StatusOK {
		return nil, fmt.Errorf("inventory reservation failed (%d): %s", resp.StatusCode, strings.TrimSpace(string(respBytes)))
	}

	var res domain.Reservation
	if err := json.Unmarshal(respBytes, &res); err != nil {
		return nil, fmt.Errorf("decode reservation response: %w", err)
	}
	allocated := make([]domain.PartAllocation, 0, len(res.Items))
	for _, it := range res.Items {
		allocated = append(allocated, domain.PartAllocation{
			SKU:           it.SKU,
			Name:          it.Name,
			Qty:           it.Qty,
			ReservationID: res.ID,
		})
	}
	return allocated, nil
}

func (s *Service) CreateWorkOrder(ctx context.Context, req domain.CreateWorkOrderRequest) (domain.WorkOrder, error) {
	title := strings.TrimSpace(req.Title)
	if title == "" {
		return domain.WorkOrder{}, fmt.Errorf("%w: title is required", ErrInvalidRequest)
	}
	priority := strings.TrimSpace(req.Priority)
	if priority == "" {
		priority = "medium"
	}
	if !domain.IsValidPriority(priority) {
		return domain.WorkOrder{}, fmt.Errorf("%w: invalid priority %q", ErrInvalidRequest, priority)
	}
	hub := strings.TrimSpace(req.Hub)
	if hub == "" {
		hub = "north-grid"
	}
	assignee := strings.TrimSpace(req.Assignee)
	if assignee == "" {
		assignee = "Tech-Alex-01"
	}
	desc := strings.TrimSpace(req.Description)
	if desc == "" {
		desc = fmt.Sprintf("Field maintenance ticket created for %s at hub %s.", title, hub)
	}

	// Reserve order number only after inventory succeeds to avoid gaps on rejected orders.
	var allocated []domain.PartAllocation
	if len(req.PartsList) > 0 {
		var err error
		allocated, err = s.reserveInventory(ctx, "pending", strings.TrimSpace(req.IdempotencyKey), req.PartsList)
		if err != nil {
			return domain.WorkOrder{}, err
		}
	} else {
		allocated = []domain.PartAllocation{}
	}

	s.mu.Lock()
	defer s.mu.Unlock()

	num := s.state.NextOrderNum
	s.state.NextOrderNum++
	s.state.ServerSeq++

	now := time.Now().UTC().Format(time.RFC3339)
	woID := fmt.Sprintf("wo-%d", num)
	code := fmt.Sprintf("WO-%d", num)

	wo := &domain.WorkOrder{
		ID:          woID,
		Code:        code,
		Title:       title,
		Status:      "open",
		Priority:    priority,
		Hub:         hub,
		Assignee:    assignee,
		Description: desc,
		EquipmentMeta: domain.EquipmentMeta{
			AssetTag:    fmt.Sprintf("AST-FLD-%d", num),
			Model:       "GX-4200",
			Subsystem:   "Field Service Unit",
			FirmwareRev: "fw-3.1.0",
			InstallYear: 2024,
			SerialCode:  fmt.Sprintf("SN-%d-STD", num),
			TelemetryBaseline: map[string]float64{
				"temp_c":        52.0,
				"pressure_kpa":  240.0,
				"vibration_rms": 1.4,
			},
			MaintenanceNotes: []string{"Standard dispatch safety lock-out verified."},
		},
		AuditTrail: []domain.AuditEntry{
			{
				Timestamp: now,
				Actor:     assignee,
				Action:    "created",
				Detail:    fmt.Sprintf("Created work order %s (%s) in hub %s.", code, priority, hub),
			},
		},
		Attachments: []domain.Attachment{},
		PartsList:   allocated,
		Version:     1,
		Seq:         s.state.ServerSeq,
		CreatedAt:   now,
		UpdatedAt:   now,
	}
	s.state.Orders[woID] = wo

	if err := s.store.Save(&s.state, "create_order", woID, code); err != nil {
		return domain.WorkOrder{}, err
	}
	return cloneWorkOrder(*wo), nil
}

func (s *Service) UpdateStatus(id string, req domain.UpdateStatusRequest) (domain.WorkOrder, error) {
	status := strings.TrimSpace(req.Status)
	if !domain.IsValidStatus(status) {
		return domain.WorkOrder{}, fmt.Errorf("%w: invalid status %q", ErrInvalidRequest, status)
	}

	s.mu.Lock()
	defer s.mu.Unlock()

	wo, ok := s.state.Orders[id]
	if !ok {
		return domain.WorkOrder{}, ErrNotFound
	}
	if req.ExpectedVersion > 0 && req.ExpectedVersion != wo.Version {
		return domain.WorkOrder{}, &VersionConflictError{ServerVersion: wo.Version}
	}

	now := time.Now().UTC().Format(time.RFC3339)
	actor := strings.TrimSpace(req.Actor)
	if actor == "" {
		actor = wo.Assignee
	}
	note := strings.TrimSpace(req.Note)
	if note == "" {
		note = fmt.Sprintf("Transitioned status from %s to %s.", wo.Status, status)
	}

	wo.Status = status
	wo.Version++
	s.state.ServerSeq++
	wo.Seq = s.state.ServerSeq
	wo.UpdatedAt = now
	wo.AuditTrail = append(wo.AuditTrail, domain.AuditEntry{
		Timestamp: now,
		Actor:     actor,
		Action:    "status_" + status,
		Detail:    note,
	})

	if err := s.store.Save(&s.state, "update_status", id, status); err != nil {
		return domain.WorkOrder{}, err
	}
	return cloneWorkOrder(*wo), nil
}

func (s *Service) AddNote(id string, req domain.AddNoteRequest) (domain.WorkOrder, error) {
	note := strings.TrimSpace(req.Note)
	if note == "" {
		return domain.WorkOrder{}, fmt.Errorf("%w: note is required", ErrInvalidRequest)
	}

	s.mu.Lock()
	defer s.mu.Unlock()

	wo, ok := s.state.Orders[id]
	if !ok {
		return domain.WorkOrder{}, ErrNotFound
	}
	if req.ExpectedVersion > 0 && req.ExpectedVersion != wo.Version {
		return domain.WorkOrder{}, &VersionConflictError{ServerVersion: wo.Version}
	}

	now := time.Now().UTC().Format(time.RFC3339)
	actor := strings.TrimSpace(req.Actor)
	if actor == "" {
		actor = wo.Assignee
	}

	wo.Version++
	s.state.ServerSeq++
	wo.Seq = s.state.ServerSeq
	wo.UpdatedAt = now
	wo.AuditTrail = append(wo.AuditTrail, domain.AuditEntry{
		Timestamp: now,
		Actor:     actor,
		Action:    "note_added",
		Detail:    note,
	})

	if err := s.store.Save(&s.state, "add_note", id, actor); err != nil {
		return domain.WorkOrder{}, err
	}
	return cloneWorkOrder(*wo), nil
}

func cloneWorkOrder(wo domain.WorkOrder) domain.WorkOrder {
	cp := wo
	if wo.EquipmentMeta.TelemetryBaseline != nil {
		cp.EquipmentMeta.TelemetryBaseline = make(map[string]float64, len(wo.EquipmentMeta.TelemetryBaseline))
		for k, v := range wo.EquipmentMeta.TelemetryBaseline {
			cp.EquipmentMeta.TelemetryBaseline[k] = v
		}
	}
	cp.EquipmentMeta.MaintenanceNotes = append([]string(nil), wo.EquipmentMeta.MaintenanceNotes...)
	cp.AuditTrail = append([]domain.AuditEntry(nil), wo.AuditTrail...)
	cp.Attachments = append([]domain.Attachment(nil), wo.Attachments...)
	cp.PartsList = append([]domain.PartAllocation(nil), wo.PartsList...)
	return cp
}
