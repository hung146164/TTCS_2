#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."

WEB_PORT="${WEB_PORT:-8040}"
BUILD_SANDBOXES="${BUILD_SANDBOXES:-0}"

echo "============================================================"
echo "  AI ORCHESTRATOR — CÀI ĐẶT & KHỞI CHẠY NHANH (LINUX / MACOS)"
echo "============================================================"

if ! command -v docker >/dev/null 2>&1; then
  echo "❌ Máy chưa cài Docker Engine / Docker Desktop." >&2
  echo "   Hướng dẫn: https://docs.docker.com/get-started/get-docker/" >&2
  exit 1
fi

if ! docker compose version >/dev/null 2>&1; then
  echo "❌ Cần Docker Compose v2 (docker compose version)." >&2
  exit 1
fi

if ! docker info >/dev/null 2>&1; then
  echo "❌ Chưa kết nối được Docker Daemon." >&2
  echo "   • Windows/macOS: hãy mở Docker Desktop." >&2
  echo "   • Linux (lỗi permission denied với docker.sock): chạy 2 lệnh sau rồi chạy lại:" >&2
  echo "       sudo systemctl enable --now docker && sudo usermod -aG docker \"\$USER\"" >&2
  echo "       newgrp docker" >&2
  exit 1
fi

# Check RAM recommendation (non-blocking warning)
if [ -r /proc/meminfo ]; then
  MEM_GB=$(awk '/MemTotal/ {printf "%.0f", $2/1024/1024}' /proc/meminfo)
  if [ "${MEM_GB:-8}" -lt 6 ]; then
    echo "⚠️  Cảnh báo: Máy có ${MEM_GB}GB RAM (khuyến nghị >= 8GB để chạy đồng thời nhiều Worker + Sandbox)."
  fi
fi

mkdir -p studio_vault/00_INBOX_THA_VAO_DAY

if [ "$BUILD_SANDBOXES" = "1" ] || [ "${1:-}" = "--with-sandboxes" ]; then
  echo "▶ [1/3] Build sẵn các ảnh Sandbox & Worker (--profile images)..."
  docker compose --profile images build
else
  echo "▶ [1/3] Bỏ qua build ảnh Sandbox nặng (có thể chạy sau: bash scripts/setup.sh --with-sandboxes)"
fi

echo "▶ [2/3] Khởi động cụm dịch vụ chính (Postgres 17, Orchestrator :${WEB_PORT}, Worker Manager :8060)..."
docker compose up -d --build

echo "▶ [3/3] Đang chờ Web Dashboard sẵn sàng tại http://127.0.0.1:${WEB_PORT} ..."
READY=0
for _ in $(seq 1 45); do
  if curl -fsS "http://127.0.0.1:${WEB_PORT}/api/health" >/dev/null 2>&1; then
    READY=1
    break
  fi
  sleep 2
done

echo ""
if [ "$READY" = "1" ]; then
  echo "✅ AI ORCHESTRATOR ĐÃ SẴN SÀNG!"
  echo "   • Giao diện chính : http://127.0.0.1:${WEB_PORT}"
  echo "   • Worker Manager  : http://127.0.0.1:8060"
  echo "   • Tài liệu (/docs): http://127.0.0.1:${WEB_PORT}/docs"
  echo ""
  echo "👉 3 bước bắt đầu nhanh (hoặc bấm 'Nạp Dự án Mẫu' ngay trên Web để xem demo 0 cần API Key):"
  echo "   1. Mở Worker Manager (:8060) để tạo/đăng nhập CLI Worker (Codex / Antigravity) hoặc nhập API Key."
  echo "   2. Vào tab 'Đội ngũ AI' trên Web (:8040) để gắn AI cho 6 vai trò."
  echo "   3. Bấm nút '+' tạo dự án mới (hoặc xem ngay Dự án Mẫu 5 giai đoạn)."

  if command -v xdg-open >/dev/null 2>&1 && [ -n "${DISPLAY:-}" ]; then
    xdg-open "http://127.0.0.1:${WEB_PORT}" >/dev/null 2>&1 &
  elif command -v open >/dev/null 2>&1; then
    open "http://127.0.0.1:${WEB_PORT}" >/dev/null 2>&1 &
  fi
else
  echo "⚠️  Web khởi động hơi chậm. Hãy chạy kiểm tra bằng: bash scripts/doctor.sh"
fi
