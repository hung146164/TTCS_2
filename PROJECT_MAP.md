# PROJECT_MAP.md — Bản đồ Dòng chảy `ai-orchestrator`

> **Đọc trong 60 giây:** Nền tảng điều phối đa tác tử AI tự vận hành (FastAPI + PostgreSQL 17 + Docker Sandboxes + nhóm CLI Workers cấu hình linh hoạt; Coding Squad chạy song song tối đa 3 ghế `dev_1/2/3`, `max_concurrency=6`).

## Dòng chảy 1 chiều chính
```text
Web UI (web/ :8040) ──► FastAPI Entry (app.py + routers/) ──► PostgreSQL 17 (core/db.py)
Worker UI (manager/ :8060) ──► docker-proxy (:2375) ────────► CLI Workers & Sandboxes
                                                                      │
                                                                      ▼
                                          OrchestrationEngine (core/engine/dispatcher.py)
                                                                      │
         ┌──────────────────────┬─────────────────────────────┬───────┴───────────────┐
         ▼                      ▼                             ▼                       ▼
   Stage 1: PM & BA      Stage 2: Architect          Stage 3: Coding Squad     Stage 4 & 5: QA & Deploy
  (stage_pm_ba.py)      (stage_architect.py)        (stage_coding.py +         (stage_qa.py, stage_deploy.py)
                                                     core/coding_squad.py)
                                                                      │
                                                                      ▼
                  Infra & Guardrails: llm_runner · workspace_git · docker_sandbox ·
                                      harness_gates · spec_kit · context_slicer · github_ci
```

## Mục lục Module theo Tầng

### 1. Entry & HTTP Routers (`app.py`, `routers/`)
- `app.py`: Khởi tạo FastAPI (:8040), Vault Fernet (`data/vault.key`), cấu hình `ROLES`/`SQUAD_SEATS`, gắn routers.
- `routers/projects_routes.py`: CRUD dự án, Brownfield import/profile, chat PM, quản trị `company_lessons`, executive overview.
- `routers/gates_routes.py`: Duyệt Cổng 1/2/3, dispatch BA/Architect/Coding/QA/Deploy, xử lý Objection, tạm dừng/hủy/thử lại job.
- `routers/delivery_routes.py`: SSE live stream, Git Commit Diff, Docker Local Preview (:81xx), tải APK/Handover ZIP, Android QA.
- `routers/plugins_routes.py` & `routers/workspace.py`: Cài/cập nhật Plugin Git và lắp ráp sub-routers `/api`.

### 2. Orchestration Engine (`core/engine/`)
- `dispatcher.py`: Vòng lặp async claim job (`FOR UPDATE SKIP LOCKED`), heartbeat lease, `recover_stale_jobs`, `max_concurrency=6`.
- `stage_pm_ba.py`: Tiếp nhận dự án, BA viết đặc tả FR/AC, `BA:challenger` phản biện chéo, xử lý tin nhắn/hotfix.
- `stage_architect.py`: Sinh ADR + API Contract + Wave Kim Cương DAG, kiểm định Spec-Kit, `Architect:auditor` thẩm định chéo.
- `stage_coding.py` *(legacy lớn — tính năng mới tách ra `core/`)*: Thi công trên Git Worktree cô lập, Sandbox verify, PR Diff Review, merge `main`.
- `stage_qa.py`: QA 3 tầng (Sandbox unit test → Adversarial QA Cấp 2 → Playwright BrowserEnv 4 kích thước → Phiếu nghiệm thu T3).
- `stage_deploy.py` & `prompts.py`: Đóng gói 0-token, Docker Local Preview, GitHub Actions CI APK và bộ system prompt chuẩn.

### 3. Core Domain, Guardrails & Memory (`core/`)
- `coding_squad.py`, `role_pools.py`, `contracts.py`: Điều phối 3 ghế Dev song song, Wave Overlap Guard, failover chuỗi tài khoản, lược đồ Pydantic.
- `harness_gates.py`, `spec_kit.py`, `context_slicer.py`: 17 bộ lọc tĩnh 0-token, PreMerge path guard, Spec-Kit Analyze, rút gọn ngữ cảnh AST.
- `budget_escalation.py`, `qa_triage.py`, `repo_profiler.py`: Phân loại lỗi, leo thang `Coding:lead`, phân tầng lỗi QA, quét kho Git có sẵn.
- `company_memory.py`, `lessons_ledger.py`, `plugin_registry.py`: Bộ nhớ bài học `company_lessons`, sổ cái kinh nghiệm và kho Plugin.
- `play_release.py`, `asset_broker.py`, `diagram_standards.py`, `runtime_stacks.py`, `deploy_templates.py`, `handover.py`: Phát hành Play, đóng gói bàn giao, chuẩn Mermaid và bộ mẫu stack.
- `core/skills/`: Sổ tay công nghệ (`flutter_mobile.md`, `python_fastapi.md`, `node_react.md`) và domain playbooks.

### 4. Infra Adapters, Runtime & Frontend
- `core/db.py` *(legacy lớn)*: SQLAlchemy CoreStore quản lý 8 bảng nghiệp vụ lõi trên PostgreSQL 17.
- `core/llm_runner.py`, `core/cli_adapters.py`: Gọi API/CLI Worker qua giao thức stdin, nối phiên KV-Cache, ghép cặp Cross-AI.
- `core/workspace_git.py`, `core/docker_sandbox.py`, `core/github_ci.py`, `core/android_qa.py`: Git Worktree, Sandbox 2 pha mạng (`--network none`), CI APK & ADB QA.
- `manager/`: Dịch vụ Worker Manager độc lập (:8060) quản lý container CLI Worker và đăng nhập OAuth (`manager/app.py`, `manager/index.html`).
- `docker/` & `docker-proxy/`: Tiến trình `docker/worker.py`, robot `docker/qa_browser_audit.py`, 6 Dockerfile và cổng lọc default-deny `docker-proxy/proxy.py`.
- `web/`: Giao diện Dashboard (:8040), cổng `/docs` offline, `web/js/*` và `web/vendor/mermaid.min.js`.

### 5. Scripts, Tests & Benchmarks
- `scripts/` & root scripts: `start-windows.bat`, `stop-windows.bat`, `scripts/setup.sh`, `scripts/start.sh`, `scripts/stop-all.sh`, `scripts/doctor.sh`, `scripts/ui_audit.py`.
- `tests/` (15 tệp) & 5 tệp kiểm thử cấp root (`test_core_engine.py`, `test_proxy.py`, `test_manager.py`, `test_worker.py`, `test_connections.py`).
- `benchmarks/`: Bộ pilot thử nghiệm (`pilot_v1/tasks.json` + 10 `hidden_oracles/`).
