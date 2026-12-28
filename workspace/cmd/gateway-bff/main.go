package main

import (
	"context"
	"log"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	"time"

	"fieldops-platform/internal/bff"
)

func main() {
	port := getenv("GATEWAY_PORT", "18080")
	orderURL := getenv("ORDER_URL", "http://127.0.0.1:18082")
	inventoryURL := getenv("INVENTORY_URL", "http://127.0.0.1:18081")
	webDir := getenv("WEB_DIR", "./web")

	gw := bff.NewGateway(orderURL, inventoryURL, webDir)
	srv := &http.Server{
		Addr:              ":" + port,
		Handler:           gw.Handler(),
		ReadHeaderTimeout: 5 * time.Second,
	}

	go func() {
		log.Printf("gateway-bff listening on :%s (order=%s inventory=%s web=%s)", port, orderURL, inventoryURL, webDir)
		if err := srv.ListenAndServe(); err != nil && err != http.ErrServerClosed {
			log.Fatalf("gateway-bff listen error: %v", err)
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
