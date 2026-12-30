# AI Orchestrator

Nền tảng mã nguồn mở chạy cục bộ (**self-hosted, offline-first**) giúp điều phối đội ngũ đa tác tử AI theo quy trình phát triển phần mềm **5 giai đoạn** (`PM`, `BA`, `Architect`, `Coding`, `QA`, `Deploy`). Hệ thống hỗ trợ kết nối linh hoạt nhiều tài khoản CLI (`OpenAI Codex`, `Google Antigravity`) và API Key, hỗ trợ tạo dự án mới (**Greenfield**) lẫn nhập kho Git có sẵn (**Brownfield**), kiểm duyệt chéo khác họ AI (**Cross-AI Review**), thực thi kiểm thử trong Docker Sandbox khóa mạng (`--network none`), đóng gói **Handover ZIP** và biên dịch **Android Release APK** trên GitHub Actions CI.

---

## 1. Tính năng cốt lõi

- **Điều phối 6 vai trò & Ghế song song:** Phân công linh hoạt tài khoản CLI (qua Worker Manager `:8060`) hoặc API Key (`OpenAI`, `Gemini`, `Anthropic`, `Groq`, `Ollama / OpenAI-compatible`) cho 6 phòng ban, bật 2 đến 3 ghế Coding chạy song song (`dev_1..dev_3`) và thiết lập chuỗi dự phòng tự động chuyển đổi (failover).
- **Quy trình 5 giai đoạn & 3 cổng kiểm duyệt:** Lưu trữ bất biến theo phiên bản cho 10 loại hồ sơ chuẩn hóa (`Evidence`, `Requirement`, `ADR`, `API Contract`, `Task Contract`, `Spec-Kit Analysis`, `Source Code`, `Test Result`, `Bug Ticket`, `Deployment Manifest`) với 3 chế độ tự chủ (`Steer`, `Semi-Auto`, `Autonomous`).
- **Thi công song song Wave Kim Cương & Phản biện chéo Cross-AI:** Phân tách công việc theo đồ thị Wave DAG, mỗi tác tử lập trình trên nhánh **Git Worktree** cô lập theo danh sách tệp không giao nhau (`allowed_files`), kết hợp phản biện chéo khác họ mô hình (`OpenAI Codex <-> Google Antigravity`) và tái sử dụng phiên CLI (`KV-Cache`).
- **Phòng thủ đa lớp trên Docker:** Mọi dịch vụ chỉ lắng nghe trên `127.0.0.1`; khóa API và GitHub PAT được mã hóa bằng Fernet (`AES-128-CBC + HMAC-SHA256`); chỉ duy nhất cổng lọc mặc định từ chối `docker-proxy` gắn `/var/run/docker.sock`; mọi Sandbox chạy tài khoản thường (`uid=1000`, `CapDrop: ALL`, `no-new-privileges`) và ngắt mạng (`--network none`) ở pha kiểm thử.
- **17 bộ lọc tĩnh 0-token & Bộ nhớ bài học:** Tự động quét lỗi cú pháp, mã giả, tệp quá dài, phạm vi tệp và các mẫu mã nguồn có nguy cơ gây lỗi trong dưới 0,1 giây trước khi hợp nhất; tích lũy quy tắc phòng tránh lỗi trong bảng `company_lessons` để tái sử dụng cho các dự án kế tiếp.
- **Giám sát minh bạch & Kiểm định giao diện thật:** Thanh **Live Flight Tracker** cập nhật thời gian thực qua SSE, cửa sổ **Git Commit Diff** tô màu 1 chạm ngay trên trình duyệt, đồng bộ chủ đề Sáng/Tối đạt ngưỡng tương phản chữ WCAG 2.1 mức AA và kiểm thử trình duyệt tự động bằng Playwright (4 kích thước màn hình `360x640`, `390x844`, `768x1024`, `1440x900`).
- **Đóng gói & Bàn giao đa nền tảng:** Chạy thử cục bộ tại **Docker Local Preview** (`127.0.0.1:8100-8199`), xuất gói **Handover ZIP** sạch 1 chạm và kích hoạt biên dịch **Android Release APK** trên GitHub Actions CI.

---

## 2. Yêu cầu hệ thống

- **Hệ điều hành:** Windows 10/11 (WSL2), Linux (Ubuntu/Debian 20.04+) hoặc macOS 12+.
- **Docker:** Docker Engine 24+ / Docker Desktop kèm Docker Compose v2 (`docker compose version`).
- **Phần cứng:** Tối thiểu 8 GB RAM (khuyến nghị 16 GB RAM khi chạy đồng thời nhiều CLI Worker và Playwright QA); ổ cứng trống tối thiểu 6 GB (15 đến 20 GB nếu dựng thêm image Sandbox Playwright và Flutter).
- **Cổng cục bộ sử dụng** (đều ràng buộc `127.0.0.1`):
  - `8040`: Web Dashboard (tùy chỉnh bằng biến `WEB_PORT` trong `.env`, cổng tài liệu offline tại `http://127.0.0.1:8040/docs`).
  - `8060`: AI Worker Manager (quản lý container CLI Worker, đăng nhập OAuth và cấu hình GitHub CI).
  - `8100-8199`: Docker Local Preview cho các ứng dụng Web được xây dựng ở Giai đoạn 5.

---

## 3. Hướng dẫn triển khai nhanh

### Bước 1: Chuẩn bị mã nguồn và biến môi trường
```bash
git clone <repo-url>
cd ai-orchestrator
cp .env.example .env      # Trên Windows dùng: copy .env.example .env
```

### Bước 2: Khởi chạy 1 chạm
- **Trên Windows:** Mở **Docker Desktop** (chờ trạng thái Running), sau đó nhấp đúp tệp **`start-windows.bat`**. Khi muốn tắt hệ thống (giữ nguyên dữ liệu), nhấp đúp **`stop-windows.bat`**.
- **Trên Linux / macOS:**
```bash
chmod +x scripts/*.sh cli-login.sh
bash scripts/setup.sh          # Cài đặt và khởi chạy 4 dịch vụ nền
bash scripts/doctor.sh         # (Tùy chọn) Kiểm tra sức khỏe Docker, RAM và cổng
bash scripts/stop-all.sh       # Dừng sạch toàn bộ container khi không dùng
```

### Bước 3: Dựng sẵn ảnh Worker và Sandbox (khi chạy sinh mã & kiểm thử thật)
```bash
docker compose --profile images build codex antigravity sandbox sandbox-node sandbox-qa
# Tùy chọn thêm nếu phát triển ứng dụng Flutter Mobile:
docker compose --profile images build sandbox-flutter
```

---

## 4. Hướng dẫn sử dụng

### 4.1. Khám phá nhanh trong 10 giây với Dự án Mẫu (không cần API Key)
1. Mở trình duyệt tại **`http://127.0.0.1:8040`**.
2. Nhấn **Tạo dự án mới** (hoặc thanh hướng dẫn khởi động) rồi chọn **Nạp Dự án Mẫu 5 giai đoạn (0 cần API Key)**.
3. Hệ thống nạp sẵn một dự án hoàn chỉnh có đủ 10 loại hồ sơ, sơ đồ Mermaid dựng cục bộ, bảng việc Kanban và kết quả QA để bạn trải nghiệm ngay giao diện mà chưa cần cấu hình tài khoản AI.

### 4.2. Cấu hình CLI Worker và phân công Đội ngũ AI
1. Mở **AI Worker Manager** tại **`http://127.0.0.1:8060`**, bấm **Tạo Worker**, chọn nhà cung cấp (`Codex` hoặc `Antigravity`), hoàn tất đăng nhập OAuth trong cửa sổ terminal tích hợp và chọn mô hình mong muốn.
2. Quay lại **Web Dashboard** (`:8040`) -> tab **Đội ngũ AI**, bấm **Đồng bộ Worker** (hoặc thêm API Key; mọi API Key được mã hóa Fernet trước khi lưu).
3. Gán tài khoản vào 6 phòng ban (`PM`, `BA`, `Architect`, `Coding`, `QA`, `Deploy`). Để kích hoạt phản biện chéo khác họ (**Cross-AI**), hãy ghép hai nhà cung cấp khác nhau giữa vai trò viết và vai trò thẩm định/QA; đồng thời có thể bật 2 đến 3 ghế Coding song song (`dev_1..dev_3`) và kéo thả thứ tự dự phòng failover.

### 4.3. Vận hành dự án qua 5 giai đoạn
1. **Khởi tạo (Giai đoạn 0):** Bấm **Tạo dự án mới**, chọn 1 trong 4 mẫu công nghệ (`Python FastAPI`, `Node React/Vite`, `Fullstack Web`, `Flutter Mobile`) hoặc chọn **Nhập kho Git có sẵn** (hệ thống chạy bộ phân tích cấu trúc 0-token tạo bằng chứng `EV-01..EV-N`). Chọn mức tự chủ phù hợp (`Steer`, `Semi-Auto` hoặc `Autonomous`).
2. **Phân tích nghiệp vụ & Duyệt Cổng 1 (Giai đoạn 1):** Trao đổi chốt phạm vi tại tab **PM & Điều phối**. Sau khi `BA` và `BA:challenger` hoàn tất `Requirement`, xem đặc tả tại tab **Hồ sơ & Sơ đồ**, nhập góp ý để sinh bản mới (v2, v3...) hoặc nhấn **Phê duyệt** để mở khóa Giai đoạn 2.
3. **Thiết kế kiến trúc & Duyệt Cổng 2 (Giai đoạn 2):** Xem `ADR`, `API Contract`, `Task Contract (Wave DAG)` và điểm độ phủ `Spec-Kit Analyze` (0-100). Nhấn **Phê duyệt** để bắt đầu thi công song song.
4. **Thi công song song & Kiểm duyệt Git Diff (Giai đoạn 3):** Theo dõi tiến độ trực tiếp trên thanh **Live Flight Tracker** và tab **Bảng việc (Kanban)**. Bấm trực tiếp vào mã commit trong hồ sơ `Source Code` để xem **Git Commit Diff** tô màu xanh/đỏ ngay trên trình duyệt. Có thể bấm tạm dừng hàng đợi an toàn hoặc thử lại từng gói việc bất cứ lúc nào.
5. **Kiểm thử đa tầng & Duyệt Cổng 3 (Giai đoạn 4):** Xem hồ sơ `Test Result` gồm kết quả unit test trong Sandbox khóa mạng, kiểm thử phản biện Cấp 2, ảnh chụp Playwright trên 4 kích thước màn hình và danh mục Phiếu nghiệm thu Tầng 3 (cho tính năng phần cứng di động).
6. **Xem trước & Bàn giao (Giai đoạn 5):**
   - Bấm **Khởi chạy Preview** để mở ứng dụng Web trực tiếp tại `http://127.0.0.1:81xx`.
   - Với ứng dụng Flutter, cấu hình GitHub PAT tại `:8060` rồi bấm **Build APK CI** để biên dịch bản Android Release APK trên GitHub Actions.
   - Bấm **Tải gói bàn giao (Handover ZIP)** để xuất toàn bộ mã nguồn sạch (đã loại `.worktrees`), hồ sơ kỹ thuật và kết quả QA.
7. **Quản trị Bộ nhớ Công ty:** Mở tab **Bộ nhớ Công ty** để bật/tắt, chỉnh sửa hoặc thêm mới các quy tắc phòng tránh lỗi (`company_lessons`) áp dụng cho các dự án sau.

---

## 5. Cấu trúc thư mục & Bản đồ mã nguồn

Xem chi tiết kiến trúc và danh mục module tại [PROJECT_MAP.md](PROJECT_MAP.md) và quy tắc tổ chức mã nguồn tại [AGENTS.md](AGENTS.md).

```text
ai-orchestrator/
├── app.py                   # FastAPI entrypoint (:8040), Fernet vault, quản lý kết nối AI & /docs
├── compose.yaml             # 4 dịch vụ nền (postgres, docker-proxy, manager, web) + profiles images
├── routers/                 # REST API tách theo miền (projects, gates, delivery, plugins, workspace) & SSE
├── core/
│   ├── engine/              # Lõi điều phối 5 giai đoạn (dispatcher, stage_pm_ba, stage_architect, stage_coding, stage_qa, stage_deploy)
│   ├── skills/              # Sổ tay công nghệ (python_fastapi, node_react, flutter_mobile) & Domain Playbooks
│   └── *.py                 # Guardrails 17 gates, Spec-Kit, Coding Squad, Company Memory, Sandbox, Git Worktree, CI
├── manager/                 # AI Worker Manager độc lập (:8060) quản lý CLI Worker & OAuth
├── docker-proxy/            # Cổng lọc Docker API mặc định từ chối (default-deny)
├── docker/                  # Tiến trình worker.py, robot qa_browser_audit.py và các Dockerfile Sandbox/Worker
├── web/                     # Giao diện offline-first (7 tab, Dark/Light WCAG, Mermaid.js cục bộ & /docs)
├── scripts/                 # Kịch bản cài đặt, khởi chạy, kiểm tra sức khỏe và UI audit
├── tests/ & test_*.py       # Bộ kiểm thử phân hệ, bảo mật và tích hợp (pytest)
└── benchmarks/              # Bộ nhiệm vụ pilot và hidden oracles
```

---

## 6. Lệnh vận hành & Kiểm thử

```bash
# Khởi động / dựng lại container web sau khi chỉnh sửa mã nguồn
docker compose up -d --build web

# Kiểm tra trạng thái dịch vụ và sức khỏe API
docker compose ps
curl http://127.0.0.1:8040/api/health

# Chạy bộ kiểm thử phân hệ và bảo mật (131 ca: 129 passed, 2 skipped)
.venv/bin/python -m pytest -q tests/ test_proxy.py test_manager.py test_worker.py test_connections.py

# Chạy bộ kiểm định giao diện tự động Playwright (quét 48 trạng thái khung hình Sáng/Tối)
bash scripts/ui_audit.sh
```

---

## 7. Khắc phục sự cố thường gặp

| Sự cố | Nguyên nhân phổ biến | Cách xử lý |
|---|---|---|
| `Cannot connect to Docker daemon` | Docker Desktop chưa bật hoặc dịch vụ `dockerd` chưa chạy. | Mở Docker Desktop (Windows/macOS) hoặc chạy `sudo systemctl start docker` (Linux). |
| Trùng cổng `8040` hoặc `8060` | Ứng dụng khác đang chiếm cổng cục bộ. | Đặt `WEB_PORT=8041` trong `.env` rồi chạy lại `docker compose up -d`. |
| Sandbox không chạy kiểm thử được | Chưa build các image trong profile `images`. | Chạy `docker compose --profile images build sandbox sandbox-qa`. |
| Muốn đặt lại toàn bộ dữ liệu sạch | Cần khởi tạo lại PostgreSQL và workspace từ đầu. | Chạy `docker compose down -v` (lệnh này xóa dữ liệu dự án trong Docker volume). |

---

## 8. Lưu ý bảo mật

- Không commit lên Git các tệp `.env`, `*.env`, `apikey.env`, thư mục `data/` (chứa `vault.key` và CSDL cục bộ) hay `play_exports/` (tất cả đã được chặn trong `.gitignore`).
- Không mở cổng `0.0.0.0` ra mạng công cộng và không gắn `/var/run/docker.sock` trực tiếp vào container `web` hoặc `manager`.
- Tham khảo thêm [DOCKER_GUIDE.md](DOCKER_GUIDE.md) hoặc mở cổng tài liệu tích hợp tại **`http://127.0.0.1:8040/docs`**.
