#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TASK_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
TARGET_WORKSPACE="${1:-$TASK_ROOT/workspace}"
PATCH_FILE="$SCRIPT_DIR/solution.patch"

if [[ ! -d "$TARGET_WORKSPACE" ]]; then
  echo "ERROR: target workspace directory does not exist: $TARGET_WORKSPACE" >&2
  exit 1
fi
if [[ ! -f "$PATCH_FILE" ]]; then
  echo "ERROR: solution patch not found: $PATCH_FILE" >&2
  exit 1
fi

cd "$TARGET_WORKSPACE"
if command -v patch >/dev/null 2>&1; then
  patch -p1 --batch --forward --no-backup-if-mismatch < "$PATCH_FILE"
elif command -v git >/dev/null 2>&1; then
  git apply --whitespace=nowarn -p1 "$PATCH_FILE"
else
  echo "ERROR: neither patch nor git is installed" >&2
  exit 1
fi

echo "Applied solution.patch cleanly to $TARGET_WORKSPACE"
