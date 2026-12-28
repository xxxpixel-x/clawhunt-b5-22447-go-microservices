package inventory

import (
	"encoding/json"
	"errors"
	"fmt"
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
	ErrInsufficientStock = errors.New("insufficient stock")
	ErrInvalidRequest    = errors.New("invalid request")
)

type persistedState struct {
	Items             map[string]*domain.InventoryItem `json:"items"`
	Reservations      map[string]*domain.Reservation   `json:"reservations"`
	ReservationsByKey map[string]string                `json:"reservations_by_key"`
	NextReservationID int64                            `json:"next_reservation_id"`
}

type Service struct {
	mu    sync.RWMutex
	store *store.JSONStore
	state persistedState
}

func NewService(dataDir, seedFile string) (*Service, error) {
	js, err := store.NewJSONStore(dataDir, "inventory")
	if err != nil {
		return nil, err
	}
	svc := &Service{
		store: js,
		state: persistedState{
			Items:             make(map[string]*domain.InventoryItem),
			Reservations:      make(map[string]*domain.Reservation),
			ReservationsByKey: make(map[string]string),
			NextReservationID: 1,
		},
	}
	if js.Exists() {
		if err := js.Load(&svc.state); err != nil {
			return nil, fmt.Errorf("load inventory snapshot: %w", err)
		}
		if svc.state.Items == nil {
			svc.state.Items = make(map[string]*domain.InventoryItem)
		}
		if svc.state.Reservations == nil {
			svc.state.Reservations = make(map[string]*domain.Reservation)
		}
		if svc.state.ReservationsByKey == nil {
			svc.state.ReservationsByKey = make(map[string]string)
		}
		if svc.state.NextReservationID < 1 {
			svc.state.NextReservationID = 1
		}
		return svc, nil
	}

	raw, err := os.ReadFile(seedFile)
	if err != nil {
		return nil, fmt.Errorf("read seed inventory %s: %w", seedFile, err)
	}
	var seedItems []domain.InventoryItem
	if err := json.Unmarshal(raw, &seedItems); err != nil {
		return nil, fmt.Errorf("unmarshal seed inventory: %w", err)
	}
	for i := range seedItems {
		item := seedItems[i]
		svc.state.Items[item.SKU] = &item
	}
	if err := js.Save(&svc.state, "seed", "inventory", fmt.Sprintf("seeded %d items", len(seedItems))); err != nil {
		return nil, fmt.Errorf("persist seed inventory: %w", err)
	}
	return svc, nil
}

func (s *Service) Count() int {
	s.mu.RLock()
	defer s.mu.RUnlock()
	return len(s.state.Items)
}

func (s *Service) ListItems(hub, category, skuFilter string) []domain.InventoryItem {
	s.mu.RLock()
	defer s.mu.RUnlock()

	hub = strings.TrimSpace(hub)
	category = strings.TrimSpace(category)
	skuFilter = strings.TrimSpace(skuFilter)

	out := make([]domain.InventoryItem, 0, len(s.state.Items))
	for _, it := range s.state.Items {
		if hub != "" && it.Hub != hub {
			continue
		}
		if category != "" && it.Category != category {
			continue
		}
		if skuFilter != "" && it.SKU != skuFilter {
			continue
		}
		out = append(out, *it)
	}
	sort.Slice(out, func(i, j int) bool {
		return out[i].SKU < out[j].SKU
	})
	return out
}

func (s *Service) GetItem(sku string) (domain.InventoryItem, error) {
	s.mu.RLock()
	defer s.mu.RUnlock()

	it, ok := s.state.Items[sku]
	if !ok {
		return domain.InventoryItem{}, ErrNotFound
	}
	return *it, nil
}

func (s *Service) Reserve(req domain.ReservationRequest) (domain.Reservation, bool, error) {
	s.mu.Lock()
	defer s.mu.Unlock()

	idemKey := strings.TrimSpace(req.IdempotencyKey)
	if idemKey != "" {
		if existingID, ok := s.state.ReservationsByKey[idemKey]; ok {
			if existing, exists := s.state.Reservations[existingID]; exists {
				cp := cloneReservation(*existing)
				cp.IdempotentReplay = true
				return cp, true, nil
			}
		}
	}

	if len(req.Items) == 0 {
		return domain.Reservation{}, false, fmt.Errorf("%w: items must not be empty", ErrInvalidRequest)
	}

	// Aggregate quantities per SKU to handle duplicate SKUs cleanly in one request.
	requiredBySKU := make(map[string]int, len(req.Items))
	for _, item := range req.Items {
		if strings.TrimSpace(item.SKU) == "" || item.Qty <= 0 {
			return domain.Reservation{}, false, fmt.Errorf("%w: invalid sku or qty", ErrInvalidRequest)
		}
		requiredBySKU[item.SKU] += item.Qty
	}

	// Validate all SKUs and stock atomically before mutating anything.
	for sku, qty := range requiredBySKU {
		inv, ok := s.state.Items[sku]
		if !ok {
			return domain.Reservation{}, false, fmt.Errorf("%w: unknown sku %s", ErrNotFound, sku)
		}
		if inv.AvailableQty < qty {
			return domain.Reservation{}, false, fmt.Errorf("%w: sku %s has available=%d, requested=%d", ErrInsufficientStock, sku, inv.AvailableQty, qty)
		}
	}

	now := time.Now().UTC().Format(time.RFC3339)
	resolvedItems := make([]domain.ReservationItem, 0, len(req.Items))
	for _, item := range req.Items {
		inv := s.state.Items[item.SKU]
		inv.AvailableQty -= item.Qty
		inv.ReservedQty += item.Qty
		inv.UpdatedAt = now
		resolvedItems = append(resolvedItems, domain.ReservationItem{
			SKU:  inv.SKU,
			Name: inv.Name,
			Qty:  item.Qty,
		})
	}

	resID := fmt.Sprintf("res-%05d", s.state.NextReservationID)
	s.state.NextReservationID++

	res := &domain.Reservation{
		ID:             resID,
		WorkOrderID:    req.WorkOrderID,
		IdempotencyKey: idemKey,
		Items:          resolvedItems,
		Status:         "reserved",
		CreatedAt:      now,
		UpdatedAt:      now,
	}
	s.state.Reservations[resID] = res
	if idemKey != "" {
		s.state.ReservationsByKey[idemKey] = resID
	}

	if err := s.store.Save(&s.state, "reserve", resID, fmt.Sprintf("wo=%s key=%s", req.WorkOrderID, idemKey)); err != nil {
		return domain.Reservation{}, false, err
	}
	return cloneReservation(*res), false, nil
}

func (s *Service) Release(reservationID string) (domain.Reservation, error) {
	s.mu.Lock()
	defer s.mu.Unlock()

	res, ok := s.state.Reservations[reservationID]
	if !ok {
		return domain.Reservation{}, ErrNotFound
	}
	if res.Status == "released" {
		return cloneReservation(*res), nil
	}

	now := time.Now().UTC().Format(time.RFC3339)
	for _, item := range res.Items {
		if inv, exists := s.state.Items[item.SKU]; exists {
			inv.AvailableQty += item.Qty
			if inv.ReservedQty >= item.Qty {
				inv.ReservedQty -= item.Qty
			} else {
				inv.ReservedQty = 0
			}
			inv.UpdatedAt = now
		}
	}
	res.Status = "released"
	res.UpdatedAt = now

	if err := s.store.Save(&s.state, "release", reservationID, "released reservation"); err != nil {
		return domain.Reservation{}, err
	}
	return cloneReservation(*res), nil
}

func cloneReservation(r domain.Reservation) domain.Reservation {
	cp := r
	cp.Items = append([]domain.ReservationItem(nil), r.Items...)
	return cp
}
