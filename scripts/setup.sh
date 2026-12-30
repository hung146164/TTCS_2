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
  DOCKER_BIN="$(command -v docker || true)"
  DOCKER_ERR="$(docker info 2>&1 || true)"
  echo "❌ Chưa kết nối được Docker Daemon." >&2

  if [[ "$(uname -s)" == "Darwin" ]]; then
    echo "   • macOS: Hãy mở ứng dụng Docker Desktop và đợi biểu tượng sẵn sàng rồi chạy lại." >&2
  elif [[ "$DOCKER_BIN" == *"/snap/"* ]] || (command -v snap >/dev/null 2>&1 && snap list docker >/dev/null 2>&1); then
    echo "   • Phát hiện Docker cài qua Snap ($DOCKER_BIN)." >&2
    echo "   ▶ Chạy nhanh ngay lập tức:" >&2
    echo "       sudo bash scripts/setup.sh" >&2
    echo "   • Hoặc cấp quyền nhóm docker dùng lâu dài (không cần sudo):" >&2
    echo "       sudo addgroup --system docker && sudo adduser \"\$USER\" docker" >&2
    echo "       sudo snap disable docker && sudo snap enable docker && newgrp docker" >&2
  elif command -v systemctl >/dev/null 2>&1 && systemctl --user list-unit-files docker-desktop.service >/dev/null 2>&1; then
    echo "   • Phát hiện Docker Desktop for Linux chưa bật. Chạy:" >&2
    echo "       systemctl --user start docker-desktop" >&2
  elif command -v systemctl >/dev/null 2>&1 && systemctl list-unit-files docker.service >/dev/null 2>&1; then
    echo "   • Phát hiện Docker Engine (systemd)." >&2
    echo "   • Chạy 2 lệnh sau để bật Docker và cấp quyền cho user hiện tại:" >&2
    echo "       sudo systemctl enable --now docker && sudo usermod -aG docker \"\$USER\"" >&2
    echo "       newgrp docker" >&2
  else
    echo "   • Không tìm thấy dịch vụ Docker Engine đang chạy ($DOCKER_ERR)." >&2
    echo "   • Nếu dùng Ubuntu/Debian, cài Docker Engine bản chuẩn:" >&2
    echo "       sudo apt update && sudo apt install -y docker.io docker-compose-v2" >&2
    echo "       sudo systemctl enable --now docker && sudo usermod -aG docker \"\$USER\" && newgrp docker" >&2
  fi
  exit 1
fi

# Auto-create .env from .env.example on first run
if [ ! -f .env ] && [ -f .env.example ]; then
  cp .env.example .env
  echo "▶ Đã tự tạo tệp .env từ .env.example"
fi

# Check RAM recommendation (non-blocking warning)
if [ -r /proc/meminfo ]; then
  MEM_GB=$(awk '/MemTotal/ {printf "%.0f", $2/1024/1024}' /proc/meminfo)
  if [ "${MEM_GB:-8}" -lt 6 ]; then
    echo "⚠️  Cảnh báo: Máy có ${MEM_GB}GB RAM (khuyến nghị >= 8GB để chạy đồng thời nhiều Worker + Sandbox)."
  fi
fi

mkdir -p studio_vault/00_INBOX_THA_VAO_DAY

FORCE_REBUILD=0
BUILD_SANDBOXES="${BUILD_SANDBOXES:-0}"
for arg in "$@"; do
  case "$arg" in
    --rebuild) FORCE_REBUILD=1 ;;
    --with-sandboxes) BUILD_SANDBOXES=1 ;;
  esac
done

export DOCKER_BUILDKIT=1

if [ "$BUILD_SANDBOXES" = "1" ] || [ "$FORCE_REBUILD" = "1" ]; then
  echo "▶ [1/3] Build song song đầy đủ 7 ảnh CLI Worker, Web, QA & Mobile (--profile images --profile mobile)..."
  docker compose --profile images --profile mobile build codex antigravity claude sandbox sandbox-node sandbox-qa sandbox-flutter
else
  MISSING_ALL=()
  for pair in \
    "codex:ai-orchestrator-codex:latest" \
    "antigravity:ai-orchestrator-antigravity:latest" \
    "claude:ai-orchestrator-claude:latest" \
    "sandbox:ai-orchestrator-sandbox:latest" \
    "sandbox-node:ai-orchestrator-sandbox-node:latest" \
    "sandbox-qa:ai-orchestrator-sandbox-qa:latest" \
    "sandbox-flutter:ai-orchestrator-sandbox-flutter:latest"; do
    svc="${pair%%:*}"
    img="${pair#*:}"
    if ! docker image inspect "$img" >/dev/null 2>&1; then
      MISSING_ALL+=("$svc")
    fi
  done
  if [ "${#MISSING_ALL[@]}" -gt 0 ]; then
    echo "▶ [1/3] Lần chạy đầu: đang build song song các ảnh (${MISSING_ALL[*]})..."
    docker compose --profile images --profile mobile build "${MISSING_ALL[@]}"
  else
    echo "▶ [1/3] Đã có sẵn đủ 7 ảnh Worker, Web, QA & Mobile Sandbox cục bộ (bỏ qua bước tải/build)."
  fi
fi

if docker image inspect ai-orchestrator-sandbox-flutter:latest >/dev/null 2>&1; then
  echo "▶ [1b/3] Đồng bộ Flutter SDK volume dùng chung cho tất cả Worker (nhanh, chỉ seed 1 lần)..."
  docker volume create ai-orchestrator-flutter-sdk >/dev/null 2>&1 || true
  docker volume create ai-orchestrator-flutter-cache >/dev/null 2>&1 || true
  docker run --rm --network none --user 1000 \
    -v ai-orchestrator-flutter-sdk:/dst-sdk \
    -v ai-orchestrator-flutter-cache:/dst-cache \
    ai-orchestrator-sandbox-flutter:latest \
    /bin/sh -lc 'if [ ! -x /dst-sdk/bin/flutter ]; then cp -a /sdks/flutter/. /dst-sdk/; fi; if [ ! -d /dst-cache/pub-cache ]; then cp -an /opt/flutter_seed_cache/. /dst-cache/ 2>/dev/null || true; fi'
fi

NEED_SVC_BUILD="$FORCE_REBUILD"
if [ "$NEED_SVC_BUILD" = "0" ]; then
  for svc in web manager docker-proxy; do
    if [ -z "$(docker compose images -q "$svc" 2>/dev/null || true)" ]; then
      NEED_SVC_BUILD=1
      break
    fi
  done
fi

if [ "$NEED_SVC_BUILD" = "1" ]; then
  echo "▶ [2/3] Lần chạy đầu / Rebuild: đang build và khởi động cụm dịch vụ chính..."
  docker compose up -d --build
else
  echo "▶ [2/3] Đã có sẵn image cục bộ -> khởi động nhanh (không tải/build lại)..."
  docker compose up -d
fi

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
  echo "============================================================"
  echo "✅ BUILD SUCCESS! AI ORCHESTRATOR ĐÃ SẴN SÀNG!"
  echo "============================================================"
  echo "   • Giao diện chính : http://127.0.0.1:${WEB_PORT}"
  echo "   • Worker Manager  : http://127.0.0.1:8060"
  echo "   • Tài liệu (/docs): http://127.0.0.1:${WEB_PORT}/docs"
  echo "   • Bật lại lần sau : bash scripts/setup.sh (~3 giây, không tải lại)"
  echo "   • Khi muốn tắt    : bash scripts/stop-all.sh (giữ nguyên dữ liệu)"
  echo "   • Cập nhật git mới: bash scripts/setup.sh --rebuild"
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
