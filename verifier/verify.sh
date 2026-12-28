#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TASK_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
export PATH="/usr/local/go/bin:/go/bin:$PATH"

WORKSPACE="$TASK_ROOT/workspace"
SKIP_UI=0
REPORT_PATH=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --workspace)
      WORKSPACE="$2"
      shift 2
      ;;
    --skip-ui)
      SKIP_UI=1
      shift
      ;;
    --report)
      REPORT_PATH="$2"
      shift 2
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 2
      ;;
  esac
done

TMP_DIR="$(mktemp -d -t b5-22447-vsh-XXXXXX)"
cleanup() {
  if [[ -d "$TMP_DIR/ui-run" ]]; then
    RUN_DIR="$TMP_DIR/ui-run" "$WORKSPACE/scripts/stop_all.sh" >/dev/null 2>&1 || true
  fi
  rm -rf "$TMP_DIR"
}
trap cleanup EXIT

API_JSON="$TMP_DIR/api_report.json"
UI_JSON="$TMP_DIR/ui_report.json"

set +e
python3 "$SCRIPT_DIR/test_api_and_perf.py" --workspace "$WORKSPACE" --report "$API_JSON" >/dev/null
API_RC=$?
set -e

UI_RC=0
if [[ "$SKIP_UI" -eq 0 ]]; then
  read -r GW_PORT ORD_PORT INV_PORT < <(python3 -c '
import socket
ports = []
for _ in range(3):
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    ports.append(str(s.getsockname()[1]))
    s.close()
print(" ".join(ports))
')
  set +e
  GATEWAY_PORT="$GW_PORT" \
  ORDER_PORT="$ORD_PORT" \
  INVENTORY_PORT="$INV_PORT" \
  DATA_DIR="$TMP_DIR/ui-data" \
  RUN_DIR="$TMP_DIR/ui-run" \
  BIN_DIR="$TMP_DIR/ui-bin" \
  "$WORKSPACE/scripts/start_all.sh" >/dev/null 2>&1
  START_RC=$?
  if [[ "$START_RC" -eq 0 ]]; then
    python3 "$SCRIPT_DIR/test_playwright_ui.py" --url "http://127.0.0.1:${GW_PORT}" --report "$UI_JSON" >/dev/null
    UI_RC=$?
    RUN_DIR="$TMP_DIR/ui-run" "$WORKSPACE/scripts/stop_all.sh" >/dev/null 2>&1 || true
  else
    UI_RC=1
    cat >"$UI_JSON" <<'EOF'
{"suite":"playwright_cross_device_ui","reward":0,"passed_count":0,"total_count":1,"metrics":{},"checks":[{"name":"start_services_for_ui","passed":false,"detail":"start_all.sh failed"}]}
EOF
  fi
  set -e
fi

python3 - "$API_JSON" "$UI_JSON" "$SKIP_UI" "$REPORT_PATH" <<'PY'
import json, sys
from pathlib import Path

api_path, ui_path, skip_ui, report_path = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]
api_res = json.loads(Path(api_path).read_text()) if Path(api_path).exists() else {"reward": 0, "checks": []}
if skip_ui:
    ui_res = None
    reward = 1 if api_res.get("reward") == 1 else 0
else:
    ui_res = json.loads(Path(ui_path).read_text()) if Path(ui_path).exists() else {"reward": 0, "checks": []}
    reward = 1 if (api_res.get("reward") == 1 and ui_res.get("reward") == 1) else 0

combined = {
    "task_id": "22447",
    "reward": reward,
    "skip_ui": bool(skip_ui),
    "api_suite": api_res,
    "ui_suite": ui_res,
}
txt = json.dumps(combined, indent=2)
if report_path:
    Path(report_path).parent.mkdir(parents=True, exist_ok=True)
    Path(report_path).write_text(txt)
print(txt)
sys.exit(0 if reward == 1 else 1)
PY
