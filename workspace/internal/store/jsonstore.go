package store

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"time"
)

// WALRecord captures an append-only audit entry for durable state mutations.
type WALRecord struct {
	Timestamp string `json:"timestamp"`
	Operation string `json:"operation"`
	EntityID  string `json:"entity_id"`
	Detail    string `json:"detail,omitempty"`
}

// JSONStore persists state atomically to a snapshot file plus an append-only JSONL WAL.
type JSONStore struct {
	snapshotPath string
	walPath      string
}

func NewJSONStore(dataDir, name string) (*JSONStore, error) {
	if err := os.MkdirAll(dataDir, 0o755); err != nil {
		return nil, fmt.Errorf("create data dir: %w", err)
	}
	return &JSONStore{
		snapshotPath: filepath.Join(dataDir, name+".snapshot.json"),
		walPath:      filepath.Join(dataDir, name+".wal.jsonl"),
	}, nil
}

func (s *JSONStore) Exists() bool {
	_, err := os.Stat(s.snapshotPath)
	return err == nil
}

func (s *JSONStore) Load(dst any) error {
	raw, err := os.ReadFile(s.snapshotPath)
	if err != nil {
		return err
	}
	return json.Unmarshal(raw, dst)
}

func (s *JSONStore) Save(state any, op, entityID, detail string) error {
	walEntry := WALRecord{
		Timestamp: time.Now().UTC().Format(time.RFC3339Nano),
		Operation: op,
		EntityID:  entityID,
		Detail:    detail,
	}
	line, err := json.Marshal(walEntry)
	if err != nil {
		return err
	}
	line = append(line, '\n')

	wf, err := os.OpenFile(s.walPath, os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0o644)
	if err != nil {
		return fmt.Errorf("open wal: %w", err)
	}
	if _, err := wf.Write(line); err != nil {
		_ = wf.Close()
		return fmt.Errorf("write wal: %w", err)
	}
	if err := wf.Close(); err != nil {
		return fmt.Errorf("close wal: %w", err)
	}

	payload, err := json.Marshal(state)
	if err != nil {
		return fmt.Errorf("marshal snapshot: %w", err)
	}

	dir := filepath.Dir(s.snapshotPath)
	tmp, err := os.CreateTemp(dir, ".snap-*.tmp")
	if err != nil {
		return fmt.Errorf("create temp snapshot: %w", err)
	}
	tmpName := tmp.Name()
	if _, err := tmp.Write(payload); err != nil {
		_ = tmp.Close()
		_ = os.Remove(tmpName)
		return fmt.Errorf("write temp snapshot: %w", err)
	}
	if err := tmp.Sync(); err != nil {
		_ = tmp.Close()
		_ = os.Remove(tmpName)
		return fmt.Errorf("sync temp snapshot: %w", err)
	}
	if err := tmp.Close(); err != nil {
		_ = os.Remove(tmpName)
		return fmt.Errorf("close temp snapshot: %w", err)
	}
	if err := os.Rename(tmpName, s.snapshotPath); err != nil {
		_ = os.Remove(tmpName)
		return fmt.Errorf("rename snapshot: %w", err)
	}
	return nil
}
