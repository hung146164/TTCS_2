# AI Orchestrator

Nền tảng mã nguồn mở chạy cục bộ (**self-hosted, offline-first**) mô phỏng một **Công ty Outsource Phần mềm AI** gồm **6 vai trò** (`PM`, `BA`, `Architect`, `Coding`, `QA`, `Deploy`), kết nối linh hoạt nhiều tài khoản CLI (`Codex`, `Antigravity`) và API Key, hỗ trợ cả **tạo mới (Greenfield)** lẫn **tiếp nhận repo có sẵn (Brownfield)**, đi trọn quy trình **5 giai đoạn** có **Cross-AI Review chéo họ**, **Bộ nhớ Công ty tự học**, kiểm thử độc lập trong Docker Sandbox (`--network none`), đóng gói **Client Handover ZIP** và build **Android Release APK** cài song song (`.v<N>`).

---

## 1. Tính năng nổi bật (Outsource v4 · Ratchet OS · Live Flight Tracker)

- **Điều phối đa AI theo vai trò & Squad Seats**: Gắn bất kỳ tài khoản CLI (`Codex`, `Antigravity` qua Worker Manager `:8060`) hoặc API Key (`Gemini`, `OpenAI`, `Anthropic`, `Groq`, `OpenAI-compatible / Ollama`) vào 6 vai trò và các ghế cứu hộ (`Coding:dev_1`, `Coding:lead`, `QA:triage`).
- **Live Flight Tracker (Xóa hộp đen) & Trải nghiệm Ngày đầu tiên (Day-0 UX)**:
  - Thanh tiến độ cố định hiển thị trực tiếp **5 chặng chạy thật** của ticket (`Nhận lệnh → Sửa mã nguồn → 17 Gate 0-token → Sandbox Test → Merge main`), danh sách file đang chỉnh sửa trong `.worktrees/` và đồng hồ chạy trực tiếp.
  - Tự động hiện **Checklist 3 bước khởi động** cho người mới, form **Tạo dự án mới** rút gọn chỉ còn 3 bước (kèm 4 thẻ mẫu 1-click), và nút **✨ Xem Dự án Mẫu (0 cần API Key)** để giảng viên / sinh viên xem trọn quy trình 5 giai đoạn ngay trong 10 giây.
- **Ratchet OS (Hệ điều hành tự tiến hóa — 17 Gate 0-token + Lessons Ledger)**:
  - **17 Mechanical Micro-Gates 0-token** (`core/harness_gates.py`) tự động chặn lỗi kinh điển trước khi merge (kiến trúc 1 chiều `shared/ → features/`, cấm stub, chống OOM giải nén cloud, chống crash ONNX input ngắn, kiểm tra AdMob Banner/Rewarded timeout, chống giật parallax).
  - **Bộ nhớ Công ty tự học (`company_lessons`)**: Tự lưu bài học thực chiến, tự tiêm vào Spec-Kit Constitution của mọi dự án cùng stack và tự gắn cờ leo thang thành Gate khi lỗi lặp lại ≥2 lần.
- **Studio Asset Vault (`core/asset_broker.py`)**: Kho tài nguyên âm thanh / đồ họa dùng chung (`./studio_vault`, tùy chỉnh qua `STUDIO_VAULT_HOST_DIR` trong `.env`), tự phân loại, quét alpha/màu chủ đạo và tìm kiếm nhanh qua `/api/vault/search`.
- **Cross-AI Principal Tech Review & PR Diff Review**: Khi cấu hình ≥2 họ AI (VD: `Codex` + `Antigravity`), hệ thống tự động chọn AI **khác họ** để phản biện Kiến trúc (ADR/Task Contract) và soi `git diff` thực tế trước khi merge.
- **Vận hành Agency trọn gói**:
  - **Brownfield Existing Repo Import & 0-Token Profiler**: Nhập repo Git có sẵn (có SSRF URL Guard), tự lập hồ sơ cấu trúc mã nguồn 0-token thành `Evidence`.
  - **5 Multi-Industry Domain Playbooks**: `SaaS / CRM`, `E-Commerce`, `Realtime Media / Mobile`, `AI / RAG Automation`, `Landing / Agency`.
  - **1-Click Client Handover ZIP**: Đóng gói trọn bộ mã nguồn sạch + `README_HANDOVER.md` + tài liệu kỹ thuật + kết quả QA.
  - **Tổng quan Công ty (Executive Dashboard · Tab mới)**: Theo dõi toàn tổ chức về dự án, Token mới vs **KV-Cache tiết kiệm**, số **0-Token Gates** và chất lượng các phòng ban.
- **Lõi bền vững chuẩn sự kiện**: PostgreSQL 17 + hàng đợi `execution_jobs` (`FOR UPDATE SKIP LOCKED`) + tự thu hồi job treo (`Stale Job Recovery`) + đồng bộ thời gian thực qua **SSE**.
- **Harness v3 & An toàn Docker tuyệt đối**:
  - CLI worker và Sandbox chạy non-root (`uid=1000`, `CapDrop: ALL`, `no-new-privileges:true`), chỉ giao tiếp qua `docker-proxy` whitelist.
  - Mỗi Task Coding chạy trên **Git Worktree cô lập** (`exec_uuid`), qua **0-Token Micro-Gates**, **PreMergeGate** (chống sửa protected paths / dotfile `.github/*`, chống xóa test, net-diff theo `base_sha`, cấm `-X theirs`) và kiểm thử air-gapped **`--network none`**.
  - **QA Cấp 2 phản biện độc lập** + **Interactive Multi-Screen Playwright QA** (tự bật Flutter Semantics, bấm luồng nhiều màn hình, chụp ảnh bằng chứng) + **Visual/UX Critique**.
- **Mobile Flutter 3, On-Device AI & GitHub Actions APK Build Farm**:
  - Hỗ trợ build 2 pha (`flutter pub get` có mạng vào `/flutter-cache` → khóa `--network none` cho `analyze / test / build web`), tự nhúng font Roboto cục bộ cho Web Preview offline.
  - Hỗ trợ nhúng **On-Device AI Models** (như `sherpa-onnx` Zipformer-vi) qua `tool/fetch_models.sh` (tự tải trên GitHub CI, không làm phình Git).
  - **GitHub Actions CI Release APK (arm64)** tự động tăng **suffix cài song song (`.v1`, `.v2`, `.v3`… + nhãn `(vN)` trên launcher)** để cài cùng lúc nhiều bản thử nghiệm trên 1 điện thoại, kèm công cụ **Audio-in-the-Loop QA** (`scripts/audio_qa_benchmark.py`).

---

## 2. Yêu cầu hệ thống (khi mang sang máy mới)

- **Hệ điều hành**: Linux, macOS, hoặc Windows (WSL2).
- **Docker Engine / Docker Desktop** + **Docker Compose v2** (`docker compose version`).
- **RAM khuyến nghị**: tối thiểu 8 GB (để chạy đồng thời PostgreSQL, Orchestrator, Manager, 2–4 CLI workers và Sandbox).
- **Cổng cục bộ sử dụng** (đều chỉ bind trên `127.0.0.1`):
  - `8040` — **AI Orchestrator** (đổi bằng `WEB_PORT=8050`, tài liệu hướng dẫn tích hợp tại `http://127.0.0.1:8040/docs`)
  - `8060` — **AI Worker Manager** (quản lý & đăng nhập CLI workers, API Vault, GitHub CI Build Farm)
  - `8100–8199` — **Docker Local Preview** cho các ứng dụng được tạo ở Giai đoạn 5

---

## 3. Khởi chạy nhanh 1-Click (Windows · Linux · macOS)

### Trên Windows (Khuyên dùng cho sinh viên)
1. Cài và mở **Docker Desktop**.
2. Giải nén hoặc `git clone` thư mục dự án, sau đó **nháy đúp file `start-windows.bat`** (tự kiểm tra Docker, khởi chạy hệ thống và tự mở trình duyệt tới `http://127.0.0.1:8040`).
3. Khi muốn tắt sạch toàn bộ container: nháy đúp **`stop-windows.bat`**.

### Trên Linux / macOS
```bash
# Cài đặt & khởi chạy 1 lệnh (tự kiểm tra Docker, RAM, cổng và mở trình duyệt)
bash scripts/setup.sh

# (Tùy chọn) Kiểm tra sức khỏe môi trường & dịch vụ
bash scripts/doctor.sh

# (Tùy chọn) Build sẵn ảnh Sandbox Web/Node/Playwright QA & Mobile Flutter
docker compose --profile images --profile mobile build
```

Sau khi trình duyệt mở ra tại **`http://127.0.0.1:8040`**:
- **Muốn xem ngay không cần API Key**: Bấm **`✨ Nạp Dự án Mẫu (0 cần API)`** trên thanh hướng dẫn (hoặc trong menu **`⋯ Khác`**) để xem trọn 1 dự án hoàn chỉnh 5 giai đoạn + sơ đồ Mermaid + bảng việc + kết quả QA.
- **Muốn chạy thật với AI**:
  1. Mở **Worker Manager** (`http://127.0.0.1:8060`) để tạo & đăng nhập CLI Worker (`Codex`, `Antigravity`) hoặc nhập API Key.
  2. Vào tab **Đội ngũ AI** trên Web (`:8040`) để phân công 6 vai trò.
  3. Bấm nút **`+`** tạo dự án mới (chỉ cần nhập tên, chọn 1 trong 4 mẫu công nghệ và mô tả 2–3 câu ý tưởng).
- Xem hướng dẫn chi tiết có tìm kiếm nhanh `Ctrl+K` tại **`http://127.0.0.1:8040/docs`**.

---

## 4. Cấu trúc thư mục & Kiến trúc

```text
ai-orchestrator/
├── app.py                   # FastAPI entrypoint (cổng 8040), Fernet vault, quản lý kết nối AI & /docs
├── compose.yaml             # 4 service chính (postgres, web, manager, docker-proxy) + profiles images/mobile/android-qa
├── Dockerfile               # Image web Orchestrator (Python 3.12 + git + adb)
├── core/
│   ├── db.py                # PostgreSQL/SQLite schema (kèm company_lessons), SKIP LOCKED queue & Telemetry
│   ├── engine/              # Orchestrator tách module sạch (base, prompts, stage_pm_ba, stage_architect, stage_coding, stage_qa, stage_deploy)
│   ├── harness_gates.py     # PreMergeGate, 0-token Micro-Gates, protected paths, anti-test-weakening
│   ├── company_memory.py    # Bộ nhớ Công ty tự học (CRUD & auto-inject theo stack)
│   ├── repo_profiler.py     # Brownfield Git Import (SSRF Guard) & 0-token Repo Profiler
│   ├── handover.py          # 1-Click Client Handover ZIP generator
│   ├── github_ci.py         # GitHub Actions Flutter Release APK Build Farm + auto `.v<N>` suffix + retry
│   ├── android_qa.py        # ADB Device & Docker Emulator QA runner (install, launch, UI tap, screencap, logcat)
│   ├── skills/              # Stack skills (python_fastapi, node_react, flutter_mobile) + 5 Domain Playbooks
│   ├── cli_adapters.py      # Lớp CLI Adapter chuẩn hóa (Antigravity, Codex, Claude Code, Ollama)
│   ├── runtime_stacks.py    # Multi-Stack Runtime Presets (Python FastAPI, Node/Vite, Fullstack, Flutter 3)
│   ├── contracts.py         # Pydantic schemas cho 5 giai đoạn + Cross-AI Tech/PR Review
│   ├── diagram_standards.py # Company Diagram Standard v1, Mermaid sanitizer & quality gate
│   ├── llm_runner.py        # Gọi CLI Worker & API Providers, Cross-AI reviewer pairing, KV-Cache usage tracking
│   ├── workspace_git.py     # Isolated Git repo, Task Worktree, net-diff vs base_sha, ZIP export
│   └── docker_sandbox.py    # Verify (--network none), 2-Phase Install, Playwright BrowserEnv & Preview
├── routers/                 # REST API tách theo miền (projects, gates, delivery, jobs, workspace) + SSE
├── web/                     # Giao diện offline 100% (7 Tab: index.html, js/*, docs.html, vendor/mermaid.min.js)
├── manager/                 # AI Worker Manager độc lập (cổng 8060)
├── docker-proxy/            # Cổng kiểm soát Docker socket theo whitelist bảo mật nghiêm ngặt
├── docker/
│   ├── worker.py            # HTTP server bên trong mỗi CLI worker (login, quota, models, /run, /run-agentic)
│   ├── qa_browser_audit.py  # Playwright headless đa màn hình (auto Flutter semantics, click flows, screenshots)
│   ├── sandbox*.Dockerfile  # Ảnh Sandbox Python / Node / QA Playwright / Flutter 3
│   └── android-emulator.*   # (Tuỳ chọn profile `android-qa`) Headless KVM Android 13 Emulator + ADB
├── scripts/
│   ├── start.sh / stop-all.sh
│   └── audio_qa_benchmark.py # Audio-in-the-Loop QA (16kHz Vietnamese TTS + Sherpa-ONNX 250ms streaming)
└── tests/ & test_*.py       # Bộ kiểm thử tự động (94+ pytest tests)
```

---

## 5. Lưu ý quan trọng khi làm việc nhóm & mang sang máy khác

### Những gì ĐƯỢC commit lên Git
- Toàn bộ mã nguồn (`app.py`, `core/`, `routers/`, `web/`, `manager/`, `docker/`, `docker-proxy/`, `scripts/`, `compose.yaml`, `Dockerfile`, `tests/`, `test_*.py`, `README.md`, `DOCKER_GUIDE.md`).

### Những gì TUYỆT ĐỐI KHÔNG commit (đã chặn trong `.gitignore`)
- `*.env`, `.env`, `apikey.env` (chứa API key cá nhân).
- `data/` (chứa khóa mã hóa `vault.key` và dữ liệu cục bộ).
- Các Docker volume chứa phiên đăng nhập OAuth (`ai-worker-*-auth`).
- Khi sang máy mới, chỉ cần chạy `docker compose up -d --build` rồi đăng nhập lại CLI worker ở `:8060`.

---

## 6. Lệnh vận hành & kiểm thử nhanh

```bash
# Bật lại toàn bộ hệ thống
docker compose up -d

# Rebuild nhanh container web sau khi sửa code Python / Frontend / Docs
docker compose up -d --build web

# Tắt sạch toàn bộ (gồm cả CLI worker và container Preview đang chạy)
bash scripts/stop-all.sh

# Chạy toàn bộ bộ Unit Test tự động (70+ test cases)
.venv/bin/python -m pytest -q

# Chạy Bot kiểm tra giao diện Web 0-token (Playwright trong Docker — quét 40 màn hình, modal & Mermaid)
bash scripts/ui_audit.sh

# Chạy Audio-in-the-Loop QA trên file Android APK nhúng Sherpa-ONNX
python3 scripts/audio_qa_benchmark.py --apk /path/to/app-release.apk
```

Chi tiết về đăng nhập CLI, volumes và bảo mật Docker: xem thêm [DOCKER_GUIDE.md](DOCKER_GUIDE.md) hoặc mở **`http://127.0.0.1:8040/docs`**.
