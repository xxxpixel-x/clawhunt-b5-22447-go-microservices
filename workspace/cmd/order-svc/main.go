package main

import (
	"context"
	"log"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	"time"

	"fieldops-platform/internal/order"
)

func main() {
	port := getenv("ORDER_PORT", "18082")
	dataDir := getenv("DATA_DIR", "./var/data")
	seedFile := getenv("SEED_WORKORDERS_FILE", "./data/seed_workorders.json")
	inventoryURL := getenv("INVENTORY_URL", "http://127.0.0.1:18081")

	svc, err := order.NewService(dataDir, seedFile, inventoryURL)
	if err != nil {
		log.Fatalf("order-svc init failed: %v", err)
	}

	srv := &http.Server{
		Addr:              ":" + port,
		Handler:           order.NewHandler(svc),
		ReadHeaderTimeout: 5 * time.Second,
	}

	go func() {
		count, seq := svc.Stats()
		log.Printf("order-svc listening on :%s (orders=%d seq=%d)", port, count, seq)
		if err := srv.ListenAndServe(); err != nil && err != http.ErrServerClosed {
			log.Fatalf("order-svc listen error: %v", err)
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
