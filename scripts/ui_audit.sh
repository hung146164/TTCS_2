#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."

IMAGE="${SANDBOX_QA_IMAGE:-ai-orchestrator-sandbox-qa:latest}"
if ! docker image inspect "$IMAGE" >/dev/null 2>&1; then
  echo "⚙️  Đang build ảnh Playwright QA ($IMAGE)..."
  docker compose --profile images build sandbox-qa
fi

echo "🔍 Đang chạy 0-Token Automated Web UI Auditor trong Docker ($IMAGE)..."
docker run --rm --network host \
  -v "$(pwd)/scripts/ui_audit.py:/tmp/ui_audit.py:ro" \
  -e "AUDIT_WEB_URL=${AUDIT_WEB_URL:-http://127.0.0.1:${WEB_PORT:-8040}}" \
  -e "AUDIT_MANAGER_URL=${AUDIT_MANAGER_URL:-http://127.0.0.1:8060}" \
  "$IMAGE" python3 /tmp/ui_audit.py
