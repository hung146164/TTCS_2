# AI Orchestrator

Nền tảng mã nguồn mở chạy cục bộ (**self-hosted, offline-first**) mô phỏng một **Công ty Phát triển Phần mềm AI** gồm **6 vai trò** (`PM`, `BA`, `Architect`, `Coding`, `QA`, `Deploy`), kết nối linh hoạt nhiều tài khoản CLI (`Codex`, `Antigravity`) và API Key, đi trọn quy trình **5 giai đoạn** từ ý tưởng → đặc tả → kiến trúc & sơ đồ → thi công trên Git Worktree cô lập → kiểm thử độc lập trong Docker Sandbox → bàn giao và **chạy thử ứng dụng ngay trong Docker cục bộ**.

---

## 1. Tính năng nổi bật

- **Điều phối đa AI theo vai trò**: Gắn bất kỳ tài khoản CLI (`Codex`, `Antigravity` qua Worker Manager) hoặc API (`Gemini`, `OpenAI`, `Anthropic`, `Groq`, `OpenAI-compatible`) vào 6 vai trò độc lập.
- **Lõi bền vững chuẩn sự kiện**: PostgreSQL 17 + hàng đợi `execution_jobs` (`FOR UPDATE SKIP LOCKED`) + tự thu hồi job treo khi restart (`Stale Job Recovery`) + đồng bộ thời gian thực qua **SSE** + **Live Step Log**.
- **Quy chuẩn tài liệu & sơ đồ công ty (Company Diagram Standard v1)**:
  - 9 loại hồ sơ có cấu trúc & lịch sử phiên bản (`Evidence`, `Requirement`, `ADR`, `API/Interface Contract`, `Task Contract · Wave DAG`, `Source Code`, `Test Result`, `Bug Ticket`, `Deployment Manifest`).
  - Tự chấm điểm sơ đồ Mermaid (phân tầng `subgraph`, ERD đủ cột `PK/FK/UK`, Sequence có `autonumber` + `alt/else`, Wave DAG theo tầng), tự lọc lỗi cú pháp và tự sửa tối đa 1 lượt.
- **Chế độ tự chủ linh hoạt & Chính sách vận hành (v2 Oversight & Policy Engine)**:
  - Chọn ngay trên từng dự án: `Steer` (dừng duyệt đủ 3 Cổng), `Semi-Auto` (tự duyệt Gate #1 & #3, dừng duyệt Kiến trúc), hoặc `Autonomous` (tự chạy 1 mạch ra bản chạy thử Docker).
  - Chính sách phân quyền chi tiết: chọn **Runtime Stack** (`Python FastAPI + openpyxl/Pillow`, `Node 22 + React/Vite/Express`, `Fullstack`, và **`Flutter 3 · Mobile App (Android APK + Web Preview)`**), bật/tắt **Pha cài gói mạng 2 giai đoạn (`network_install`)**, giới hạn vòng tự sửa Coding (`0–3`) và vòng QA Bugfix (`0–2`), bật/tắt **QA Trình duyệt Playwright** (tự động chuyển viewport mobile `390×844` cho Flutter).
- **Telemetry & Lớp CLI Adapter chuẩn hóa**:
  - Theo dõi chi tiết Token (`input`, `output`, `thinking`), thời gian, tỷ lệ **First-Pass thật** (tách rõ ticket không cần tự sửa), và số vòng autofix theo từng phòng ban.
  - Chuẩn hóa lớp plugin `core/cli_adapters.py` (`Antigravity`, `Codex`, sẵn sàng `Claude Code`, `Ollama`).
- **Cô lập 100% trong Docker + Vòng vá cục bộ + QA Cấp 2 & BrowserEnv (Playwright)**:
  - Mỗi CLI worker chạy trong container non-root (`CapDrop: ALL`, `no-new-privileges:true`), chỉ giao tiếp qua `docker-proxy` whitelist.
  - Mỗi Task Coding chạy trên **Git Worktree riêng** + **Scope Guard** + **Targeted Patch Loop (`<<<PATCH>>>` / `<<<SEARCH>>>` / `<<<REPLACE>>>`)** + **Stagnation Guard** + **Anti-Test-Weakening Guard**, kiểm thử tự động trong container **Docker Sandbox cắt mạng (`--network none`)**.
  - **QA Cấp 2 phản biện độc lập (Creator vs. Verifier)** chạy trên worktree riêng không tin bộ test của Coding, kết hợp **BrowserEnv Playwright Chromium headless (`--network none`)** tự động quét mọi `<a href>`, phát hiện link 404, trang stub thiếu form, lỗi JS console, ảnh vỡ, tràn/đè layout và đính kèm ảnh chụp màn hình bằng chứng.
  - Giai đoạn 5 tự động khởi chạy bản **Local Preview** trong container cô lập ở cổng `127.0.0.1:8100–8199` để mở trình duyệt kiểm tra trực tiếp, tải mã nguồn `.zip`, và với dự án **Flutter Mobile** tự động đóng gói thêm file cài đặt **`app-debug.apk`** tải trực tiếp về máy Android!

---

## 2. Yêu cầu hệ thống (khi mang sang máy mới)

- **Hệ điều hành**: Linux, macOS, hoặc Windows (WSL2).
- **Docker Engine / Docker Desktop** + **Docker Compose v2** (`docker compose version`).
- **RAM khuyến nghị**: tối thiểu 8 GB (để chạy đồng thời PostgreSQL, Orchestrator, Manager, 2–4 CLI workers và Sandbox).
- **Cổng cục bộ sử dụng** (đều chỉ bind trên `127.0.0.1`):
  - `8040` — **AI Orchestrator** (có thể đổi bằng `WEB_PORT=8050`)
  - `8060` — **AI Worker Manager** (quản lý & đăng nhập CLI workers)
  - `8100–8199` — **Docker Local Preview** cho các ứng dụng được tạo ở Giai đoạn 5
  - *(PostgreSQL chạy nội bộ trong mạng Docker, không chiếm cổng `5432` của máy thật.)*

---

## 3. Cài đặt & Khởi chạy nhanh trên máy mới

### Bước 1: Lấy mã nguồn & khởi động lần đầu
```bash
git clone <url-repo-cua-ban> ai-orchestrator
cd ai-orchestrator

# Build toàn bộ image (web, manager, docker-proxy, codex, antigravity, sandbox) và bật dịch vụ
bash scripts/start.sh
```
> Lần chạy đầu tiên sẽ tải base image + cài CLI + cài runtime Python/Node cho `ai-orchestrator-sandbox:latest`, mất khoảng **3–6 phút**. Các lần sau chỉ cần `docker compose up -d`.

Sau khi chạy xong, mở trình duyệt:
- **Orchestrator (giao diện chính)**: http://127.0.0.1:8040
- **AI Worker Manager (quản lý tài khoản CLI)**: http://127.0.0.1:8060

### Bước 2: Tạo & đăng nhập Worker CLI (tại `:8060`)
1. Mở http://127.0.0.1:8060.
2. Chọn loại CLI (**Antigravity** cho tài khoản Google hoặc **Codex** cho tài khoản OpenAI), đặt tên gợi nhớ (VD: `anti-1`, `codex-1`) → bấm **Tạo worker**.
3. Bấm **Đăng nhập**, copy link OAuth mở trên trình duyệt để xác thực → quay lại bấm **Hoàn tất & kiểm tra**.
4. Chọn **Model** mong muốn trên thẻ worker (nếu cần).
5. *(Có thể tạo nhiều worker từ nhiều tài khoản khác nhau để phân bổ quota theo từng vai trò).*

### Bước 3: Kết nối Đội ngũ AI (tại `:8040`)
1. Mở http://127.0.0.1:8040 → tab **Đội ngũ AI**.
2. Bấm **Thêm kết nối**:
   - Chọn **Worker được quản lý** → chọn worker vừa tạo ở `:8060` → bấm **Kiểm tra**.
   - Hoặc chọn **API Provider** (`Gemini`, `OpenAI`, `Anthropic`, `Groq`, `OpenAI-compatible`) và nhập API Key (được mã hóa bằng Fernet vault).
3. Gán kết nối cho 6 vai trò: **`PM`**, **`BA`**, **`Architect`**, **`Coding`**, **`QA`**, **`Deploy`** *(khuyên dùng model khác nhau giữa `Coding` và `QA` để kiểm thử chéo khách quan)*.

---

## 4. Quy trình sử dụng 5 giai đoạn

1. **Khởi tạo (Giai đoạn 0)**: Bấm nút **`+`** bên cạnh bộ chọn dự án để tạo dự án mới (nhập mô tả yêu cầu; có thể nạp thêm tài liệu vào **Evidence**).
2. **Nghiệp vụ — BA & PM (Giai đoạn 1)**:
   - Trao đổi với **PM** trong khung chat (thiết kế giống ChatGPT/Gemini).
   - PM tự giao ticket cho **BA** sinh hồ sơ **Requirement** + sơ đồ User Flow / State Diagram.
   - Xem hồ sơ ở tab **Hồ sơ & Sơ đồ** → bấm **Duyệt Nghiệp vụ (Cổng #1)**.
3. **Kiến trúc — Architect (Giai đoạn 2)**:
   - Chọn nhanh định hướng kỹ thuật *(khuyên dùng **Python FastAPI + SQLite + Web UI nhẹ** để chạy verify & preview offline nhanh nhất)* → bấm **Khởi chạy Giai đoạn 2 (Architect)**.
   - Architect sinh trọn bộ: **ADR** (+ 3 sơ đồ System Architecture, ERD đầy đủ cột, Core Sequence), **API/Interface Contract**, và **Task Contract · Wave DAG**.
   - Kiểm tra xong → bấm **Chốt Thiết kế & Bắt đầu Code (Gate #2)**.
4. **Thi công — Coding & Docker Sandbox (Giai đoạn 3)**:
   - Hệ thống tự tạo Git repo cô lập, lần lượt chạy từng Task (`CODE-T-01` → `CODE-T-NN`) trên **Git Worktree riêng**, kiểm tra Scope Guard và chạy `pytest` thật trong container `--network none`.
   - Bấm **Xem log** ngay trên thẻ *Đang xử lý* (hoặc tab **Bảng việc → Chi tiết**) để xem tiến trình trực tiếp từng bước và log Docker Sandbox.
5. **Kiểm thử — QA (Giai đoạn 4) & Bàn giao — Deploy (Giai đoạn 5)**:
   - Khi xong 100% Task, phòng **QA** tự động chạy kiểm thử toàn dự án trong Docker Sandbox, đối chiếu từng `FR-xx`, xuất **Test Result** và **Bug Ticket** (có nút **Giao Coding sửa Bug** nếu phát hiện lỗi).
   - Bấm **Duyệt QA & Chạy thử Docker (Cổng #3)** → phòng **Deploy** tạo `Dockerfile`, `compose.yaml`, `README_RUN.md` và **tự khởi chạy ứng dụng tại `http://127.0.0.1:81xx`**.
   - Mở thẳng link để test ứng dụng; nếu cần hỏi tài khoản đăng nhập mẫu hay báo lỗi chỉnh sửa code/giao diện, nhắn trực tiếp cho **PM** — PM sẽ trả lời từ mã nguồn hoặc phát ticket giao Coding sửa và tự khởi động lại bản chạy thử!
   - Bấm **Tải mã nguồn (.zip)** để mang sản phẩm hoàn thiện ra ngoài triển khai độc lập.

---

## 5. Cấu trúc thư mục & Kiến trúc

```text
ai-orchestrator/
├── app.py                   # FastAPI entrypoint (cổng 8040), vault mã hóa, quản lý kết nối AI
├── compose.yaml             # 4 service chính (postgres, web, manager, docker-proxy) + 3 profile images
├── Dockerfile               # Image web Orchestrator (Python 3.12 + git)
├── core/
│   ├── db.py                # PostgreSQL/SQLite schema (7 bảng), SKIP LOCKED queue, Policy & Telemetry
│   ├── cli_adapters.py      # Lớp CLI Adapter chuẩn hóa (Antigravity, Codex, Claude Code, Ollama)
│   ├── runtime_stacks.py    # Multi-Stack Custom Runtime Presets (Python FastAPI, Node/Vite, Fullstack)
│   ├── contracts.py         # Pydantic schemas cho 5 giai đoạn + <<<FILE>>>/<<<PATCH>>> parser + Validator
│   ├── diagram_standards.py # Company Diagram Standard v1, Mermaid sanitizer & quality gate
│   ├── llm_runner.py        # Gọi CLI Worker & API Providers, per-connection lock, usage tracking
│   ├── workspace_git.py     # Isolated Git repo, Task Worktree, Scope Guard, Targeted Patch, ZIP export
│   ├── docker_sandbox.py    # Verify (--network none), 2-Phase Install, Playwright BrowserEnv & Preview
│   └── engine.py            # Parallel Dispatcher, Oversight state machine, QA Cấp 2 & BrowserEnv
├── routers/
│   └── workspace.py         # REST API + SSE event stream + preview + capabilities + QA evidence PNGs
├── web/                     # Giao diện offline 100% (index.html, styles.css, app.js, vendor/mermaid.min.js)
├── manager/                 # AI Worker Manager độc lập (cổng 8060)
├── docker-proxy/            # Cổng kiểm soát Docker socket theo whitelist bảo mật nghiêm ngặt
├── docker/
│   ├── worker.py            # HTTP server bên trong mỗi CLI worker (login, quota, models, /run + usage)
│   ├── worker.Dockerfile    # Image Codex CLI worker
│   ├── antigravity.Dockerfile # Image Antigravity CLI worker
│   ├── sandbox.Dockerfile   # Image Sandbox Python 3.12 (FastAPI, SQLAlchemy, openpyxl, Pillow, Pytest, Node)
│   ├── sandbox-node.Dockerfile # Image Sandbox Node 22 (TypeScript, Vite, Vitest, esbuild)
│   ├── sandbox-qa.Dockerfile # Image Sandbox QA Playwright Chromium (--network none BrowserEnv)
│   ├── sandbox-flutter.Dockerfile # Image Sandbox Flutter 3 + Android SDK (profile `mobile`, build Web + APK)
│   └── qa_browser_audit.py  # Trình kiểm định Playwright headless tự crawl link, form, console, layout & chụp ảnh
└── scripts/
    ├── start.sh             # Build toàn bộ images và khởi động stack
    └── stop-all.sh          # Dừng sạch Compose services, CLI workers và Sandbox preview containers
```

---

## 6. Lưu ý quan trọng khi mang sang máy khác

### Những gì ĐƯỢC commit lên Git
- Toàn bộ mã nguồn (`app.py`, `core/`, `routers/`, `web/`, `manager/`, `docker/`, `docker-proxy/`, `scripts/`, `compose.yaml`, `Dockerfile`, `test_*.py`, `README.md`, `DOCKER_GUIDE.md`).

### Những gì TUYỆT ĐỐI KHÔNG commit (đã chặn trong `.gitignore`)
- `*.env`, `.env`, `apikey.env` (chứa API key cá nhân).
- `data/` (chứa khóa mã hóa `vault.key` và dữ liệu cục bộ).
- Các Docker volume chứa phiên đăng nhập OAuth (`ai-worker-*-auth`).
- Khi sang máy mới, bạn chỉ cần chạy `bash scripts/start.sh` rồi đăng nhập lại CLI worker ở `:8060` (mất ~1 phút).

### (Tùy chọn) Sao lưu & mang theo dữ liệu dự án + mã nguồn đã sinh
Nếu bạn muốn mang theo nguyên vẹn các dự án trong PostgreSQL và thư mục code đã tạo trên Docker volume sang máy khác:
```bash
# 1. Backup PostgreSQL trên máy cũ
docker exec ai-orchestrator-postgres-1 pg_dump -U orchestrator ai_orchestrator > backup_db.sql

# 2. Backup Docker volume chứa toàn bộ repo code các dự án
docker run --rm -v ai-orchestrator-workspaces:/src -v "$PWD":/out alpine \
  tar czf /out/backup_workspaces.tar.gz -C /src .

# --- Trên máy mới (sau khi đã chạy bash scripts/start.sh) ---
# Khôi phục PostgreSQL
cat backup_db.sql | docker exec -i ai-orchestrator-postgres-1 psql -U orchestrator -d ai_orchestrator

# Khôi phục repo code các dự án
docker run --rm -v ai-orchestrator-workspaces:/dst -v "$PWD":/in alpine \
  tar xzf /in/backup_workspaces.tar.gz -C /dst
```

---

## 7. Vận hành & Phát triển (Dev / Test)

```bash
# Bật lại toàn bộ hệ thống (sau lần cài đầu)
docker compose up -d

# Tắt sạch toàn bộ (gồm cả CLI worker và container Preview đang chạy)
bash scripts/stop-all.sh

# Rebuild riêng container web sau khi sửa code Python / Frontend
docker compose up -d --build web

# Rebuild riêng image Sandbox (nếu bổ sung thêm thư viện trong docker/sandbox.Dockerfile)
docker compose --profile images build sandbox

# Build module Sandbox Mobile Flutter (tách riêng profile `mobile` để build Flutter Web + Android .apk)
docker compose --profile mobile build sandbox-flutter

# Chạy bộ Unit Test tự động (69 test cases)
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt pytest
.venv/bin/pytest -v
```

---

## 8. Ghi chú về phạm vi Docker Sandbox & Xử lý sự cố

- **Kiến trúc Docker Sandbox tách module theo profile**:
  - `profiles: [images]`: `sandbox` (Python FastAPI/SQLite), `sandbox-node` (Node 22/React/Vite), `sandbox-qa` (Playwright Chromium headless `--network none`).
  - `profiles: [mobile]`: `sandbox-flutter` (Flutter 3 + Android SDK + pre-warmed Gradle/Pub cache trong `/opt/flutter_seed_cache` và volume `ai-orchestrator-flutter-cache` để build **Flutter Web Preview + Android `app-debug.apk`**).
  - Các CLI Worker (`codex`, `antigravity`) giữ nhẹ gọn độc lập, chỉ dùng chung volume `/workspaces` nên không bị phình dung lượng theo Android SDK.
- **Đổi cổng Orchestrator nếu `8040` bị trùng**: `WEB_PORT=8050 docker compose up -d`.
- **Worker báo hết Quota (429)**: Sang tab **Đội ngũ AI** đổi sang worker/API dự phòng khác rồi bấm **Thử lại** ở **Bảng việc**.
- **Chi tiết về đăng nhập CLI, volumes và bảo mật Docker**: xem thêm [DOCKER_GUIDE.md](DOCKER_GUIDE.md).
