FROM golang:1.22-bookworm

ENV PATH="/usr/local/go/bin:/go/bin:${PATH}" \
    CGO_ENABLED=1 \
    GATEWAY_PORT=18080 \
    ORDER_PORT=18082 \
    INVENTORY_PORT=18081 \
    DATA_DIR=/app/workspace/var/data \
    RUN_DIR=/app/workspace/var/run \
    BIN_DIR=/app/workspace/var/bin \
    WEB_DIR=/app/workspace/web

RUN ln -sf /usr/local/go/bin/go /usr/local/bin/go \
    && ln -sf /usr/local/go/bin/gofmt /usr/local/bin/gofmt

WORKDIR /app

COPY workspace /app/workspace
COPY solution /app/solution
COPY verifier /app/verifier
COPY instruction.md task.yaml RIGHTS_AND_PROVENANCE.md README.md /app/

RUN chmod +x /app/workspace/scripts/start_all.sh \
    /app/workspace/scripts/stop_all.sh \
    /app/solution/solve.sh \
    /app/verifier/verify.sh \
    /app/verifier/test_api_and_perf.py \
    /app/verifier/test_playwright_ui.py

# Pre-verify offline pure-stdlib Go compilation during image build
RUN cd /app/workspace \
    && mkdir -p /app/workspace/var/bin /app/workspace/var/data /app/workspace/var/run \
    && go build -buildvcs=false -o /app/workspace/var/bin/inventory-svc ./cmd/inventory-svc \
    && go build -buildvcs=false -o /app/workspace/var/bin/order-svc ./cmd/order-svc \
    && go build -buildvcs=false -o /app/workspace/var/bin/gateway-bff ./cmd/gateway-bff \
    && go build -buildvcs=false -o /app/workspace/var/bin/wo-cli ./cmd/wo-cli \
    && rm -rf /app/workspace/var

EXPOSE 18080 18081 18082

HEALTHCHECK --interval=5s --timeout=3s --start-period=10s --retries=5 \
    CMD curl -fsS http://127.0.0.1:18080/api/v1/health || exit 1

CMD ["/bin/bash", "-c", "trap '/app/workspace/scripts/stop_all.sh; exit 0' SIGTERM SIGINT; /app/workspace/scripts/start_all.sh && tail -F /app/workspace/var/run/gateway-bff.log /app/workspace/var/run/order-svc.log /app/workspace/var/run/inventory-svc.log"]
