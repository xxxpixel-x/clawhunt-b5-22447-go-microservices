package main

import (
	"context"
	"log"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	"time"

	"fieldops-platform/internal/inventory"
)

func main() {
	port := getenv("INVENTORY_PORT", "18081")
	dataDir := getenv("DATA_DIR", "./var/data")
	seedFile := getenv("SEED_INVENTORY_FILE", "./data/seed_inventory.json")

	svc, err := inventory.NewService(dataDir, seedFile)
	if err != nil {
		log.Fatalf("inventory-svc init failed: %v", err)
	}

	srv := &http.Server{
		Addr:              ":" + port,
		Handler:           inventory.NewHandler(svc),
		ReadHeaderTimeout: 5 * time.Second,
	}

	go func() {
		log.Printf("inventory-svc listening on :%s (items=%d)", port, svc.Count())
		if err := srv.ListenAndServe(); err != nil && err != http.ErrServerClosed {
			log.Fatalf("inventory-svc listen error: %v", err)
		}
	}()

	waitShutdown(srv)
}

func waitShutdown(srv *http.Server) {
	ch := make(chan os.Signal, 1)
	signal.Notify(ch, syscall.SIGINT, syscall.SIGTERM)
	<-ch
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	_ = srv.Shutdown(ctx)
}

func getenv(k, fallback string) string {
	if v := os.Getenv(k); v != "" {
		return v
	}
	return fallback
}
