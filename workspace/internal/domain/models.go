package domain

import "slices"

var ValidStatuses = []string{"open", "assigned", "in_progress", "completed"}
var ValidPriorities = []string{"low", "medium", "high", "critical"}
var ValidHubs = []string{"north-grid", "south-port", "east-valley", "west-ridge"}

func IsValidStatus(s string) bool {
	return slices.Contains(ValidStatuses, s)
}

func IsValidPriority(p string) bool {
	return slices.Contains(ValidPriorities, p)
}

type InventoryItem struct {
	SKU           string `json:"sku"`
	Name          string `json:"name"`
	Category      string `json:"category"`
	Hub           string `json:"hub"`
	AvailableQty  int    `json:"available_qty"`
	ReservedQty   int    `json:"reserved_qty"`
	UnitCostCents int64  `json:"unit_cost_cents"`
	UpdatedAt     string `json:"updated_at"`
}

type InventoryListResponse struct {
	Items []InventoryItem `json:"items"`
	Total int             `json:"total"`
}

type ReservationItem struct {
	SKU  string `json:"sku"`
	Name string `json:"name,omitempty"`
	Qty  int    `json:"qty"`
}

type ReservationRequest struct {
	WorkOrderID    string            `json:"workorder_id"`
	IdempotencyKey string            `json:"idempotency_key,omitempty"`
	Items          []ReservationItem `json:"items"`
}

type Reservation struct {
	ID               string            `json:"id"`
	WorkOrderID      string            `json:"workorder_id"`
	IdempotencyKey   string            `json:"idempotency_key,omitempty"`
	Items            []ReservationItem `json:"items"`
	Status           string            `json:"status"`
	IdempotentReplay bool              `json:"idempotent_replay,omitempty"`
	CreatedAt        string            `json:"created_at"`
	UpdatedAt        string            `json:"updated_at"`
}

type PartAllocation struct {
	SKU           string `json:"sku"`
	Name          string `json:"name,omitempty"`
	Qty           int    `json:"qty"`
	ReservationID string `json:"reservation_id,omitempty"`
}

type EquipmentMeta struct {
	AssetTag          string             `json:"asset_tag"`
	Model             string             `json:"model"`
	Subsystem         string             `json:"subsystem"`
	FirmwareRev       string             `json:"firmware_rev"`
	InstallYear       int                `json:"install_year"`
	SerialCode        string             `json:"serial_code"`
	TelemetryBaseline map[string]float64 `json:"telemetry_baseline"`
	MaintenanceNotes  []string           `json:"maintenance_notes"`
}

type AuditEntry struct {
	Timestamp string `json:"timestamp"`
	Actor     string `json:"actor"`
	Action    string `json:"action"`
	Detail    string `json:"detail"`
}

type Attachment struct {
	ID            string `json:"id"`
	Filename      string `json:"filename"`
	MimeType      string `json:"mime_type"`
	SizeBytes     int64  `json:"size_bytes"`
	SHA256Preview string `json:"sha256_preview"`
	Caption       string `json:"caption"`
}

type WorkOrder struct {
	ID            string           `json:"id"`
	Code          string           `json:"code"`
	Title         string           `json:"title"`
	Status        string           `json:"status"`
	Priority      string           `json:"priority"`
	Hub           string           `json:"hub"`
	Assignee      string           `json:"assignee"`
	Description   string           `json:"description"`
	EquipmentMeta EquipmentMeta    `json:"equipment_meta"`
	AuditTrail    []AuditEntry     `json:"audit_trail"`
	Attachments   []Attachment     `json:"attachments"`
	PartsList     []PartAllocation `json:"parts_list"`
	Version       int              `json:"version"`
	Seq           int64            `json:"seq"`
	CreatedAt     string           `json:"created_at"`
	UpdatedAt     string           `json:"updated_at"`
}

type WorkOrderListResponse struct {
	Items     []WorkOrder `json:"items"`
	Total     int         `json:"total"`
	ServerSeq int64       `json:"server_seq"`
}

type CreateWorkOrderRequest struct {
	Title          string           `json:"title"`
	Priority       string           `json:"priority"`
	Hub            string           `json:"hub"`
	Assignee       string           `json:"assignee"`
	Description    string           `json:"description"`
	PartsList      []PartAllocation `json:"parts_list,omitempty"`
	IdempotencyKey string           `json:"idempotency_key,omitempty"`
}

type UpdateStatusRequest struct {
	Status          string `json:"status"`
	Actor           string `json:"actor,omitempty"`
	Note            string `json:"note,omitempty"`
	ExpectedVersion int    `json:"expected_version,omitempty"`
}

type AddNoteRequest struct {
	Actor           string `json:"actor,omitempty"`
	Note            string `json:"note"`
	ExpectedVersion int    `json:"expected_version,omitempty"`
}

type ErrorResponse struct {
	Error         string `json:"error"`
	Message       string `json:"message,omitempty"`
	ServerVersion int    `json:"server_version,omitempty"`
}
