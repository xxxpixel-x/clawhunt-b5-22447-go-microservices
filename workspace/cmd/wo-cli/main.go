package main

import (
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"net/http"
	"os"
	"strings"
	"time"
)

type listEnvelope struct {
	Items []struct {
		ID       string `json:"id"`
		Code     string `json:"code"`
		Status   string `json:"status"`
		Priority string `json:"priority"`
		Hub      string `json:"hub"`
		Version  int    `json:"version"`
		Seq      int64  `json:"seq"`
		Title    string `json:"title"`
	} `json:"items"`
}

func main() {
	if len(os.Args) < 2 {
		fmt.Fprintln(os.Stderr, "usage: wo-cli <list|sync|replay> [flags]")
		os.Exit(2)
	}
	sub := os.Args[1]
	args := os.Args[2:]

	switch sub {
	case "list":
		runList(args)
	case "sync":
		fmt.Fprintln(os.Stderr, "error: sync subcommand is not yet implemented")
		os.Exit(1)
	case "replay":
		fmt.Fprintln(os.Stderr, "error: replay subcommand is not yet implemented")
		os.Exit(1)
	default:
		fmt.Fprintf(os.Stderr, "unknown subcommand %q\n", sub)
		os.Exit(2)
	}
}

func runList(args []string) {
	fs := flag.NewFlagSet("list", flag.ExitOnError)
	gateway := fs.String("gateway", "http://127.0.0.1:18080", "gateway base URL")
	_ = fs.Parse(args)

	client := &http.Client{Timeout: 8 * time.Second}
	url := strings.TrimRight(*gateway, "/") + "/api/v1/workorders"
	resp, err := client.Get(url)
	if err != nil {
		fmt.Fprintf(os.Stderr, "request failed: %v\n", err)
		os.Exit(1)
	}
	defer resp.Body.Close()

	body, err := io.ReadAll(resp.Body)
	if err != nil {
		fmt.Fprintf(os.Stderr, "read response failed: %v\n", err)
		os.Exit(1)
	}
	if resp.StatusCode != http.StatusOK {
		fmt.Fprintf(os.Stderr, "gateway returned %d: %s\n", resp.StatusCode, string(body))
		os.Exit(1)
	}

	var env listEnvelope
	if err := json.Unmarshal(body, &env); err != nil {
		fmt.Fprintf(os.Stderr, "decode failed: %v\n", err)
		os.Exit(1)
	}
	for _, item := range env.Items {
		fmt.Printf("%s | %-11s | %-8s | %-11s | v%d | seq=%d | %s\n",
			item.Code, item.Status, item.Priority, item.Hub, item.Version, item.Seq, item.Title)
	}
}
