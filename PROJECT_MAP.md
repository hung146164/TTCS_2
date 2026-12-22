# PROJECT_MAP.md — Bản đồ Dòng chảy `ai-orchestrator`

> **Đọc trong 60 giây:** Hệ thống là công ty phần mềm AI tự vận hành (FastAPI + PostgreSQL/SQLite + Docker Sandboxes + 3 CLI Workers song song).

## Dòng chảy 1 chiều chính
```text
Web UI (web/) ──► FastAPI Entry (app.py + routers/) ──► PostgreSQL/SQLite (core/db.py)
                                                               │
                                                               ▼
                                          OrchestrationEngine (core/engine/dispatcher.py)
                                                               │
         ┌──────────────────────┬──────────────────────────────┼───────────────────────┐
         ▼                      ▼                              ▼                       ▼
   Stage 1: PM & BA      Stage 2: Architect           Stage 3: Coding Squad     Stage 4 & 5: QA & Deploy
  (stage_pm_ba.py)      (stage_architect.py)         (stage_coding.py +         (stage_qa.py, stage_deploy.py)
                                                      core/coding_squad.py)
                                                               │
                                                               ▼
                  Infra & Guardrails: llm_runner · workspace_git · docker_sandbox ·
                                      harness_gates · context_slicer · github_ci · android_qa
```

## Mục lục Module theo Tầng

### 1. Entry & HTTP Routers (Cổng vào mỏng)
- `app.py`: Khởi tạo FastAPI, Vault mã hóa, danh sách `ROLES`/`SQUAD_SEATS` (`dev_1/2/3`, `lead`), gắn routers.
- `routers/projects_routes.py`: CRUD dự án, chat với PM, theo dõi tiến độ/telemetry.
- `routers/gates_routes.py`: Duyệt Gate #1/#2/#3, dispatch Coding/QA/Bugfix, phản biện Objection.
- `routers/delivery_routes.py`: Preview Docker cục bộ, tải APK/ZIP, chạy Android Emulator / ADB QA.
- `routers/plugins_routes.py`: Cài/cập nhật/gỡ Plugin từ Git HTTPS URL, pre-warm cache & bật/vendor cho từng dự án.
- `routers/workspace.py`: Đọc cây tệp & nội dung mã nguồn dự án khách.

### 2. Orchestration Engine (`core/engine/` — Trái tim điều phối)
- `core/engine/dispatcher.py`: Vòng lặp async claim job (`SKIP LOCKED`), heartbeat lease, cancel sạch, `max_concurrency=6`.
- `core/engine/stage_pm_ba.py`: Tiếp nhận dự án, BA viết đặc tả, PM phản biện chéo, xử lý tin nhắn/hotfix.
- `core/engine/stage_architect.py`: Sinh ADR + Interface Contract + Diamond Wave DAG, Tech Review chéo.
- `core/engine/stage_coding.py` *(legacy lớn — tính năng mới tách ra `core/`)*: Thi công trên Git Worktree cô lập, Sandbox verify, PR Review & Defense, merge nguyên khối.
- `core/engine/stage_qa.py`: QA 3 tầng (Coding verify reuse cache → Adversarial QA → Playwright BrowserEnv → Visual UX Gate).
- `core/engine/stage_deploy.py`: Đóng gói 0-token template, bật Docker Local Preview, kích GitHub Actions CI APK (`.vN`).
- `core/engine/prompts.py`: Bộ system prompt chuẩn công ty (Architect, Coding, QA, PR Review/Defense/Tie-breaker).

### 3. Core Domain & Guardrails (`core/` — Logic tách gọn, 0-token)
- `core/coding_squad.py`: Điều phối 3 Dev song song (`dev_1/2/3`), Wave Overlap Guard 0-token, `module_ownership`, Owner-Routed Bugfix, Fast Verify helpers.
- `core/role_pools.py`: Cấu hình pool model theo từng vai trò (giới hạn min/max, ranh giới Active/Fallback, phân loại lỗi failover).
- `core/plugin_registry.py`: Kho Plugin cài từ Git URL, khóa `commit_sha`, auto-detect manifest/guide, vendor sạch vào `<app>/packages/<slug>`.
- `core/harness_gates.py`: 0-token Micro-Gates (syntax, stub, Anti-God-File Sweet Spot, ngược chiều import), PreMerge path guard, Error Slicer.
- `core/context_slicer.py`: AST/Regex Skeleton + Auto Repo GPS Index (cắt 40–60% token đọc code).
- `core/budget_escalation.py`: Phân loại lỗi 0-token, quản lý ngân sách task & leo thang `Coding:lead`.
- `core/contracts.py`: Pydantic schema & DAG wave serializer (`_path_overlap`).
- `core/qa_triage.py`: Fail-fast 0-token bug builder, Hash Cache, Human UAT checklist.
- `core/company_memory.py`: Học bài học kinh nghiệm từ bugfix & PR Review.
- `core/skills/`: Sổ tay stack (`flutter_mobile.md`, `python_fastapi.md`, `node_react.md`) & domain playbooks.

### 4. Infra Adapters & Web Frontend
- `core/db.py` *(legacy lớn — giữ gọn khi thêm query)*: SQLAlchemy CoreStore (PostgreSQL 17 / SQLite fallback).
- `core/llm_runner.py`: Gọi API/CLI Worker, `resolve_seat`, khóa theo từng worker (`_lock_for`), Cross-AI pairing.
- `core/workspace_git.py`: Tạo/merge/checkpoint Git Worktree cô lập, đồng bộ `build/web`.
- `core/docker_sandbox.py`: Chạy verify `--network none`, Playwright BrowserEnv, Local Preview qua `docker-proxy`.
- `core/github_ci.py` & `core/android_qa.py`: Build Android Release APK `.vN` trên GitHub CI & test ADB/Emulator.
- `web/js/`: Giao diện tĩnh (`state.js`, `team.js`, `chat.js`, `artifacts.js`, `board.js`, `docs.js`).
