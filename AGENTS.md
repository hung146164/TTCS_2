# AGENTS.md — AI Orchestrator Codebase Map & Engineering Rules

> **Read this file first.** It maps every domain to its exact module so AI agents can locate and edit code in 1–2 reads without scanning the full repository.

## 1. Quick Routing Table (Task / Bug → Exact Files)

| Need to inspect or modify… | Primary File(s) |
|---|---|
| Job queue, PostgreSQL schema, lease heartbeat, telemetry | `core/db.py`, `core/engine/dispatcher.py` |
| System prompts, UI standards, Stack Skills | `core/engine/prompts.py`, `core/skills/*.md`, `core/diagram_standards.py` |
| Context Slicing (AST Skeleton), 0-token Micro-Gates, Error Slicer | `core/context_slicer.py`, `core/harness_gates.py` |
| Stage 0–1 (PM chat intent, BA Requirement spec) | `core/engine/stage_pm_ba.py` |
| Stage 2 (Architect ADR, API Contract, Wave DAG, Mermaid repair) | `core/engine/stage_architect.py` |
| Stage 3 (Coding Git Worktree, Agentic CLI, Patch/Autofix, Bugfix) | `core/engine/stage_coding.py`, `core/workspace_git.py`, `core/budget_escalation.py` |
| Stage 4 (QA Tiered T0..T3, Fail-Fast 0-token, Visual UX, Human UAT) | `core/engine/stage_qa.py`, `core/qa_triage.py`, `docker/qa_browser_audit.py` |
| Stage 5 (Deploy Manifest, 0-token Templates, Local Preview, APK/CI) | `core/engine/stage_deploy.py`, `core/deploy_templates.py`, `core/github_ci.py`, `core/docker_sandbox.py` |
| Runtime Stacks (`python-fastapi`, `node-react-vite`, `flutter-mobile`) | `core/runtime_stacks.py`, `docker/sandbox*.Dockerfile` |
| CLI adapters (`antigravity`, `codex`) & LLM runner | `core/cli_adapters.py`, `core/llm_runner.py`, `docker/worker.py` |
| FastAPI Workspace REST APIs & SSE | `routers/projects_routes.py`, `routers/gates_routes.py`, `routers/delivery_routes.py` |
| Connections, Role assignments & encrypted Fernet Vault (`:8040`) | `app.py`, `core/github_ci.py` |
| Worker & Connection Manager (`:8060` — CLI, API Keys, GitHub CI) | `manager/app.py`, `manager/index.html` |
| Docker socket security whitelist | `docker-proxy/proxy.py`, `test_proxy.py` |
| Frontend UI (`:8040`) — State, SSE, Topbar Lamp, Project switcher | `web/js/state.js` |
| Frontend UI (`:8040`) — Tab 1: Workspace Chat, Gates, Policy, Evidence | `web/js/chat.js` |
| Frontend UI (`:8040`) — Tab 2: Artifacts, Deployment Manifest, APK/CI | `web/js/artifacts.js`, `web/js/mermaid.js` |
| Frontend UI (`:8040`) — Tab 3–4: Board, Zero-Jitter Log Modal, Events | `web/js/board.js` |
| Frontend UI (`:8040`) — Tab 5: AI Team (Worker Sync, Dead-Model Guard) | `web/js/team.js` |

## 2. Module Layout

```text
app.py                      # FastAPI entrypoint (:8040), Fernet vault, connections/roles/github-ci APIs
core/
  engine/                   # OrchestrationEngine (composed from stage mixins; import via `from core.engine import OrchestrationEngine`)
    __init__.py             # Public facade exports
    dispatcher.py           # Event loop, lease heartbeat (60s/900s), concurrency, _emit_progress
    prompts.py              # All 6-role System Prompts + STUDIO_UI_DESIGN_STANDARD
    helpers.py              # Quota detection, token usage merge, metrics builder
    stage_pm_ba.py          # PM + BA
    stage_architect.py      # Architect + Mermaid quality gate
    stage_coding.py         # Coding Worktree + Agentic CLI + Autofix + Bugfix
    stage_qa.py             # Adversarial QA + Playwright BrowserEnv
    stage_deploy.py         # Deploy + Local Preview + GitHub CI APK + Local arm64 APK
  db.py                     # SQLAlchemy CoreStore (PostgreSQL 17 / SQLite), SKIP LOCKED queue
  contracts.py              # Pydantic schemas + <<<FILE>>>/<<<PATCH>>> parser + validators
  workspace_git.py          # Isolated Git repo, Task Worktree, Scope Guard, APK locator, ZIP export
  docker_sandbox.py         # Ephemeral verify/install/QA/Flutter containers + Local Preview (:8100-8199)
  github_ci.py              # Encrypted GitHub CI config + safe ephemeral-header git push + Actions polling
  context_slicer.py         # Rule-based AST/Regex Skeleton context elision + auto PROJECT_MAP.md
  harness_gates.py          # 0-token Static Micro-Gates, Surgical Error Slicer & Failure Distiller
  budget_escalation.py      # 0-token Failure Classifier, Lead-Reserved Task Budget & Escalation State Machine
  deploy_templates.py       # 0-token Deterministic Deploy Templates (Flutter, Python FastAPI, Node)
  qa_triage.py              # 0-token QA Tiering (T0..T3), Fail-Fast Bug Synthesis, Human UAT Checklist & Hash Cache
  skills/                   # Per-stack Engineering Playbooks (`flutter_mobile.md`, `python_fastapi.md`, `node_react.md`)
  runtime_stacks.py         # Stack presets (`python-fastapi`, `node-react-vite`, `fullstack-py-node`, `flutter-mobile`)
  llm_runner.py             # RoleLLMRunner (Agentic workspace & JSON/text calls, retry on empty)
  cli_adapters.py           # CLI plugin registry (`antigravity`, `codex`, `claude_code`, `ollama`)
  diagram_standards.py      # Company Diagram Standard v1 + Mermaid sanitizer
routers/
  workspace.py              # Thin facade mounting projects, gates, and delivery sub-routers
  schemas.py                # Request Pydantic models + Markdown artifact exporter
  projects_routes.py        # System capabilities, Projects CRUD, Evidence, Chat, Artifact edit/export
  gates_routes.py           # Gate #1/#2/#3 approvals, Role dispatch, Objections, Pause/Retry/Cancel
  delivery_routes.py        # Local Preview, Flutter APK/GitHub CI, QA PNGs, Workspace ZIP, SSE stream
web/
  index.html                # Single-page shell (100% offline, no external CDN)
  styles.css                # Design system CSS
  js/                       # Ordered domain scripts (loaded cleanly without bundler)
    state.js -> chat.js -> mermaid.js -> artifacts.js -> board.js -> team.js
manager/                    # Centralized Worker, API Key & GitHub CI Manager (:8060)
docker-proxy/proxy.py       # Strict Docker socket capability gateway
docker/                     # Worker & modular Sandbox Dockerfiles (`images` & `mobile` profiles)
```

## 3. Five AI-Native Codebase Rules (Always Follow)

1. **5-Line File Manifest Header**: Every `.py` and `.js` module starts with a concise docstring listing `Domain`, `Public`/`Defines`, `Depends`, and `CalledBy`/`LoadedBy`. Read lines 1–15 first before reading a full file.
2. **250–600 Line Sweet Spot**: Split by business domain / stage / UI tab whenever a file exceeds ~650 lines. Never fragment into dozens of tiny 30-line files; keep related code colocated.
3. **Zero-Breaking Facades**: Keep stable entrypoints (`from core.engine import OrchestrationEngine`, `create_workspace_router(store, engine)`) when refactoring internals.
4. **Predictable Naming**: Backend stage handlers are always `_run_<stage>_job`; frontend tab renderers are always `render<Tab>()`.
5. **Update `AGENTS.md`**: Whenever adding a new module or moving a responsibility, update Section 1 & 2 above in the same commit.

## 4. Non-Negotiable Security & Reliability Invariants

- **Docker isolation**: All sandboxes & CLI workers run non-root (`uid=1000`), `CapDrop: ALL`, `no-new-privileges:true`, through `docker-proxy/proxy.py` image/bind/port whitelists. Verify runs with `--network none`.
- **No secret leaks**: API keys and GitHub PATs live strictly encrypted in Fernet `data/vault.key`. Never write credentials into workspace `.git/config`, `.env` committed to Git, or exported `.zip` archives.
- **Modular Docker profiles**: Keep Web/QA sandboxes under `profiles: [images]` and Flutter/Android SDK strictly under `profiles: [mobile]`; keep CLI worker images lean.
- **Lease safety**: Active jobs renew leases via 60s heartbeat (`extend_job_lease`) and `active_job_ids` guards so long Coding/Flutter/CI runs are never reclaimed concurrently.

## 5. Verification Commands

```bash
# Run full unit & security test suite (must pass 100%)
.venv/bin/pytest -q

# Syntax-check all modular frontend scripts
for f in web/js/*.js; do node --check "$f"; done

# Rebuild & restart web + manager after code changes
docker compose up -d --build web manager
```
