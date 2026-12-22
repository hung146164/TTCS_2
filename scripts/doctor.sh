#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."

WEB_PORT="${WEB_PORT:-8040}"
FAILS=0

ok()   { echo "  [PASS] $*"; }
warn() { echo "  [WARN] $*"; }
fail() { echo "  [FAIL] $*"; FAILS=$((FAILS + 1)); }

echo "============================================================"
echo "  AI ORCHESTRATOR — KIỂM TRA SỨC KHỎE MÔI TRƯỜNG (DOCTOR)"
echo "============================================================"

# 1. Docker & Compose
if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
  ok "Docker Engine đang chạy ($(docker version --format '{{.Server.Version}}' 2>/dev/null || echo 'ok'))"
else
  fail "Docker chưa cài hoặc chưa bật (hãy mở Docker Desktop / systemctl start docker)"
fi

if docker compose version >/dev/null 2>&1; then
  ok "Docker Compose v2 sẵn sàng ($(docker compose version --short 2>/dev/null || echo 'v2'))"
else
  fail "Thiếu Docker Compose v2"
fi

# 2. System resources
if [ -r /proc/meminfo ]; then
  MEM_GB=$(awk '/MemTotal/ {printf "%.1f", $2/1024/1024}' /proc/meminfo)
  MEM_INT=$(awk '/MemTotal/ {printf "%d", $2/1024/1024}' /proc/meminfo)
  if [ "${MEM_INT:-0}" -ge 8 ]; then
    ok "RAM hệ thống: ${MEM_GB} GB (>= 8 GB khuyến nghị)"
  else
    warn "RAM hệ thống: ${MEM_GB} GB (khuyến nghị >= 8 GB khi chạy nhiều Worker)"
  fi
fi

DISK_AVAIL_GB=$(df -BG . | awk 'NR==2 {gsub(/G/,"",$4); print $4}')
if [ "${DISK_AVAIL_GB:-0}" -ge 5 ]; then
  ok "Dung lượng đĩa trống: ${DISK_AVAIL_GB} GB"
else
  warn "Dung lượng đĩa trống thấp: ${DISK_AVAIL_GB} GB (cần >= 5 GB cho Docker images)"
fi

# 3. Studio Vault path check
VAULT_DIR="${STUDIO_VAULT_HOST_DIR:-./studio_vault}"
if [ -f .env ]; then
  ENV_VAULT=$(grep -E '^STUDIO_VAULT_HOST_DIR=' .env | tail -n 1 | cut -d= -f2- || true)
  if [ -n "$ENV_VAULT" ]; then VAULT_DIR="$ENV_VAULT"; fi
fi
if [ -d "$VAULT_DIR" ]; then
  ok "Studio Asset Vault tồn tại tại: ${VAULT_DIR}"
else
  warn "Thư mục Studio Vault (${VAULT_DIR}) chưa tồn tại — sẽ tự tạo khi chạy setup.sh"
fi

# 4. Live HTTP Health Probes
if curl -fsS "http://127.0.0.1:${WEB_PORT}/api/health" >/dev/null 2>&1; then
  ok "AI Orchestrator Web đang hoạt động tại http://127.0.0.1:${WEB_PORT}"
else
  warn "AI Orchestrator Web chưa chạy trên cổng ${WEB_PORT} (chạy: bash scripts/setup.sh)"
fi

if curl -fsS "http://127.0.0.1:8060/api/workers" >/dev/null 2>&1; then
  ok "Worker Manager đang hoạt động tại http://127.0.0.1:8060"
else
  warn "Worker Manager chưa phản hồi trên cổng 8060"
fi

# 5. Container overview
if docker compose ps --status running >/dev/null 2>&1; then
  RUNNING=$(docker compose ps --status running --services 2>/dev/null | tr '\n' ' ' | sed 's/ $//')
  if [ -n "$RUNNING" ]; then
    ok "Container Compose đang chạy: ${RUNNING}"
  else
    warn "Chưa có container Compose nào đang chạy"
  fi
fi

echo "------------------------------------------------------------"
if [ "$FAILS" -eq 0 ]; then
  echo "✅ Môi trường ĐẠT CHUẨN! Sẵn sàng chạy AI Orchestrator."
else
  echo "❌ Phát hiện ${FAILS} lỗi nghiêm trọng cần xử lý trước khi chạy."
  exit 1
fi
