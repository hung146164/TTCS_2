#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
if ! command -v docker >/dev/null 2>&1; then
  echo "Cần cài và mở Docker Engine/Desktop trước: https://docs.docker.com/get-started/get-docker/" >&2
  exit 1
fi
if ! docker compose version >/dev/null 2>&1; then
  echo "Cần Docker Compose v2. Hãy cài/cập nhật Docker Compose trước." >&2
  exit 1
fi
if ! docker info >/dev/null 2>&1; then
  echo "Chưa kết nối được Docker Engine. Hãy mở Docker và kiểm tra quyền Docker của tài khoản hiện tại." >&2
  exit 1
fi
docker compose --profile images build
docker compose up -d --build
echo "Orchestrator: http://127.0.0.1:${WEB_PORT:-8040}"
echo "Worker Manager: http://127.0.0.1:8060"
