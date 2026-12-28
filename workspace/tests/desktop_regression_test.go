package tests

import (
	"bytes"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"testing"

	"fieldops-platform/internal/bff"
	"fieldops-platform/internal/domain"
	"fieldops-platform/internal/inventory"
	"fieldops-platform/internal/order"
)

type testStack struct {
	dataDir string
	invSrv  *httptest.Server
	ordSrv  *httptest.Server
	gwSrv   *httptest.Server
}

func startTestStack(t *testing.T, dataDir string) *testStack {
	t.Helper()
	seedInv := filepath.Join("..", "data", "seed_inventory.json")
	seedOrd := filepath.Join("..", "data", "seed_workorders.json")
	webDir := filepath.Join("..", "web")

	invSvc, err := inventory.NewService(dataDir, seedInv)
	if err != nil {
		t.Fatalf("inventory.NewService: %v", err)
	}
	invSrv := httptest.NewServer(inventory.NewHandler(invSvc))

	ordSvc, err := order.NewService(dataDir, seedOrd, invSrv.URL)
	if err != nil {
		invSrv.Close()
		t.Fatalf("order.NewService: %v", err)
	}
	ordSrv := httptest.NewServer(order.NewHandler(ordSvc))

	gw := bff.NewGateway(ordSrv.URL, invSrv.URL, webDir)
	gwSrv := httptest.NewServer(gw.Handler())

	return &testStack{
		dataDir: dataDir,
		invSrv:  invSrv,
		ordSrv:  ordSrv,
		gwSrv:   gwSrv,
	}
}

func (s *testStack) Close() {
	s.gwSrv.Close()
	s.ordSrv.Close()
	s.invSrv.Close()
}

func TestDesktopRegressionHealthAndSeededList(t *testing.T) {
	stack := startTestStack(t, t.TempDir())
	defer stack.Close()

	resp, err := http.Get(stack.gwSrv.URL + "/api/v1/health")
	if err != nil {
		t.Fatalf("health GET failed: %v", err)
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("expected 200 from health, got %d", resp.StatusCode)
	}

	woResp, err := http.Get(stack.gwSrv.URL + "/api/v1/workorders")
	if err != nil {
		t.Fatalf("workorders GET failed: %v", err)
	}
	defer woResp.Body.Close()
	if woResp.StatusCode != http.StatusOK {
		t.Fatalf("expected 200 from workorders, got %d", woResp.StatusCode)
	}

	var list domain.WorkOrderListResponse
	if err := json.NewDecoder(woResp.Body).Decode(&list); err != nil {
		t.Fatalf("decode workorders: %v", err)
	}
	if list.Total != 48 || len(list.Items) != 48 {
		t.Fatalf("expected 48 seeded workorders, got total=%d len=%d", list.Total, len(list.Items))
	}
	first := list.Items[0]
	if first.Description == "" || first.EquipmentMeta.AssetTag == "" || len(first.AuditTrail) == 0 || len(first.Attachments) == 0 || len(first.PartsList) == 0 {
		t.Fatalf("expected full desktop fields on workorder %s, got %+v", first.ID, first)
	}

	// Filter check
	fResp, err := http.Get(stack.gwSrv.URL + "/api/v1/workorders?hub=north-grid&status=open")
	if err != nil {
		t.Fatalf("filtered GET failed: %v", err)
	}
	defer fResp.Body.Close()
	var filtered domain.WorkOrderListResponse
	if err := json.NewDecoder(fResp.Body).Decode(&filtered); err != nil {
		t.Fatalf("decode filtered: %v", err)
	}
	if filtered.Total == 0 {
		t.Fatalf("expected at least 1 open workorder in north-grid")
	}
	for _, wo := range filtered.Items {
		if wo.Hub != "north-grid" || wo.Status != "open" {
			t.Fatalf("filter violation: got hub=%s status=%s", wo.Hub, wo.Status)
		}
	}

	// Static HTML check
	webResp, err := http.Get(stack.gwSrv.URL + "/")
	if err != nil {
		t.Fatalf("web root GET failed: %v", err)
	}
	defer webResp.Body.Close()
	if webResp.StatusCode != http.StatusOK {
		t.Fatalf("expected 200 from web root, got %d", webResp.StatusCode)
	}
}

func TestDesktopRegressionCreateStatusAndInventoryDeduction(t *testing.T) {
	dataDir := t.TempDir()
	stack := startTestStack(t, dataDir)

	// Read initial inventory for PART-001
	var invBefore domain.InventoryItem
	resp, err := http.Get(stack.invSrv.URL + "/internal/v1/items/PART-001")
	if err != nil {
		t.Fatalf("get PART-001: %v", err)
	}
	if err := json.NewDecoder(resp.Body).Decode(&invBefore); err != nil {
		t.Fatalf("decode PART-001: %v", err)
	}
	resp.Body.Close()

	// Create workorder reserving 3 units of PART-001
	createBody, _ := json.Marshal(domain.CreateWorkOrderRequest{
		Title:       "Desktop Regression Valve Check",
		Priority:    "high",
		Hub:         "north-grid",
		Assignee:    "Tech-Alex-01",
		Description: "Verify relief valve actuation during regression suite.",
		PartsList:   []domain.PartAllocation{{SKU: "PART-001", Qty: 3}},
	})
	cResp, err := http.Post(stack.gwSrv.URL+"/api/v1/workorders", "application/json", bytes.NewReader(createBody))
	if err != nil {
		t.Fatalf("create workorder: %v", err)
	}
	if cResp.StatusCode != http.StatusCreated {
		t.Fatalf("expected 201 creating workorder, got %d", cResp.StatusCode)
	}
	var created domain.WorkOrder
	if err := json.NewDecoder(cResp.Body).Decode(&created); err != nil {
		t.Fatalf("decode created: %v", err)
	}
	cResp.Body.Close()
	if created.Version != 1 || created.Seq <= 48 || len(created.PartsList) != 1 {
		t.Fatalf("unexpected created workorder: %+v", created)
	}

	// Verify inventory deducted by 3
	var invAfter domain.InventoryItem
	resp, _ = http.Get(stack.invSrv.URL + "/internal/v1/items/PART-001")
	_ = json.NewDecoder(resp.Body).Decode(&invAfter)
	resp.Body.Close()
	if invAfter.AvailableQty != invBefore.AvailableQty-3 || invAfter.ReservedQty != invBefore.ReservedQty+3 {
		t.Fatalf("inventory mismatch: before=%+v after=%+v", invBefore, invAfter)
	}

	// Insufficient stock must fail with 409 and not create order
	badBody, _ := json.Marshal(domain.CreateWorkOrderRequest{
		Title:     "Oversubscribed Part Request",
		Priority:  "low",
		Hub:       "north-grid",
		PartsList: []domain.PartAllocation{{SKU: "PART-001", Qty: 99999}},
	})
	badResp, err := http.Post(stack.gwSrv.URL+"/api/v1/workorders", "application/json", bytes.NewReader(badBody))
	if err != nil {
		t.Fatalf("oversubscribed POST: %v", err)
	}
	badResp.Body.Close()
	if badResp.StatusCode != http.StatusConflict {
		t.Fatalf("expected 409 for insufficient stock, got %d", badResp.StatusCode)
	}

	// Update status via PATCH
	patchBody, _ := json.Marshal(domain.UpdateStatusRequest{
		Status:          "in_progress",
		Actor:           "Tech-Alex-01",
		Note:            "Started diagnostics",
		ExpectedVersion: created.Version,
	})
	req, _ := http.NewRequest(http.MethodPatch, stack.gwSrv.URL+"/api/v1/workorders/"+created.ID+"/status", bytes.NewReader(patchBody))
	req.Header.Set("Content-Type", "application/json")
	pResp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatalf("patch status: %v", err)
	}
	if pResp.StatusCode != http.StatusOK {
		t.Fatalf("expected 200 on status patch, got %d", pResp.StatusCode)
	}
	var updated domain.WorkOrder
	_ = json.NewDecoder(pResp.Body).Decode(&updated)
	pResp.Body.Close()
	if updated.Status != "in_progress" || updated.Version != 2 || updated.Seq <= created.Seq {
		t.Fatalf("unexpected updated order: %+v", updated)
	}

	// Stale expected_version must return 409
	staleReq, _ := http.NewRequest(http.MethodPatch, stack.gwSrv.URL+"/api/v1/workorders/"+created.ID+"/status", bytes.NewReader(patchBody))
	staleReq.Header.Set("Content-Type", "application/json")
	sResp, err := http.DefaultClient.Do(staleReq)
	if err != nil {
		t.Fatalf("stale patch: %v", err)
	}
	sResp.Body.Close()
	if sResp.StatusCode != http.StatusConflict {
		t.Fatalf("expected 409 on stale version, got %d", sResp.StatusCode)
	}

	// Restart stack against the same dataDir and confirm durability
	stack.Close()
	restarted := startTestStack(t, dataDir)
	defer restarted.Close()

	gResp, err := http.Get(restarted.gwSrv.URL + "/api/v1/workorders/" + created.ID)
	if err != nil {
		t.Fatalf("get after restart: %v", err)
	}
	defer gResp.Body.Close()
	if gResp.StatusCode != http.StatusOK {
		t.Fatalf("expected 200 after restart, got %d", gResp.StatusCode)
	}
	var reloaded domain.WorkOrder
	_ = json.NewDecoder(gResp.Body).Decode(&reloaded)
	if reloaded.Status != "in_progress" || reloaded.Version != 2 || reloaded.Seq != updated.Seq {
		t.Fatalf("state lost across restart: %+v", reloaded)
	}
}

func TestDesktopRegressionInventoryIdempotencyAndRelease(t *testing.T) {
	stack := startTestStack(t, t.TempDir())
	defer stack.Close()

	var before domain.InventoryItem
	r0, _ := http.Get(stack.invSrv.URL + "/internal/v1/items/PART-002")
	_ = json.NewDecoder(r0.Body).Decode(&before)
	r0.Body.Close()

	reqPayload, _ := json.Marshal(domain.ReservationRequest{
		WorkOrderID: "wo-test-idem",
		Items:       []domain.ReservationItem{{SKU: "PART-002", Qty: 4}},
	})
	callReserve := func() (int, domain.Reservation) {
		req, _ := http.NewRequest(http.MethodPost, stack.invSrv.URL+"/internal/v1/reservations", bytes.NewReader(reqPayload))
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("Idempotency-Key", "idem-key-part-002")
		resp, err := http.DefaultClient.Do(req)
		if err != nil {
			t.Fatalf("reserve call: %v", err)
		}
		defer resp.Body.Close()
		var res domain.Reservation
		_ = json.NewDecoder(resp.Body).Decode(&res)
		return resp.StatusCode, res
	}

	code1, res1 := callReserve()
	code2, res2 := callReserve()
	if code1 != http.StatusCreated || code2 != http.StatusOK || res1.ID != res2.ID || !res2.IdempotentReplay {
		t.Fatalf("idempotency failed: code1=%d res1=%+v code2=%d res2=%+v", code1, res1, code2, res2)
	}

	var mid domain.InventoryItem
	r1, _ := http.Get(stack.invSrv.URL + "/internal/v1/items/PART-002")
	_ = json.NewDecoder(r1.Body).Decode(&mid)
	r1.Body.Close()
	if mid.AvailableQty != before.AvailableQty-4 {
		t.Fatalf("expected single deduction of 4, before=%d mid=%d", before.AvailableQty, mid.AvailableQty)
	}

	relResp, err := http.Post(stack.invSrv.URL+"/internal/v1/reservations/"+res1.ID+"/release", "application/json", nil)
	if err != nil || relResp.StatusCode != http.StatusOK {
		t.Fatalf("release failed: err=%v resp=%v", err, relResp)
	}
	relResp.Body.Close()

	var after domain.InventoryItem
	r2, _ := http.Get(stack.invSrv.URL + "/internal/v1/items/PART-002")
	_ = json.NewDecoder(r2.Body).Decode(&after)
	r2.Body.Close()
	if after.AvailableQty != before.AvailableQty {
		t.Fatalf("expected stock restored to %d, got %d", before.AvailableQty, after.AvailableQty)
	}
}
