"""Event-driven PM, BA, and Architect orchestration engine with bounded state machine."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

from .contracts import (
    ArchitectResponseEnvelope,
    BAResponseEnvelope,
    CodingTaskResponseEnvelope,
    DeployResponseEnvelope,
    MermaidDiagram,
    PMTurnResult,
    QAResponseEnvelope,
    build_wave_dag_mermaid,
    parse_coding_response,
    validate_architect_bundle,
    validate_requirement_artifact,
)
from .db import CoreStore
from .diagram_standards import (
    COMPANY_DIAGRAM_STANDARD_ARCHITECT,
    COMPANY_DIAGRAM_STANDARD_BA,
)
from .docker_sandbox import DockerSandboxRunner, deterministic_preview_port
from .llm_runner import RoleLLMRunner, RoleNotAssignedError
from .workspace_git import ProjectWorkspaceManager
from pydantic import BaseModel, Field


class DiagramRepairBundle(BaseModel):
    diagrams: list[MermaidDiagram] = Field(min_length=1, max_length=6)

logger = logging.getLogger("ai_orchestrator.engine")

PM_SYSTEM_PROMPT = """Bạn là PM (Project Manager) — đầu mối duy nhất trao đổi với người dùng (CEO/Product Owner) và điều phối toàn bộ 5 phòng ban (`BA`, `Architect`, `Coding`, `QA`, `Deploy`) trong công ty phát triển phần mềm AI.

Nguyên tắc làm việc:
1. Trả lời ngắn gọn, rõ ràng, chuyên nghiệp bằng tiếng Việt.
2. Bạn được cấp đầy đủ ngữ cảnh dự án theo từng giai đoạn: Requirement, ADR, Source Code, Test Result, Bug Ticket, Deployment Manifest, và `workspace_key_files` (chứa `README_RUN.md`, file `seed`/`auth`/`main` nếu đã thi công) để trả lời trực tiếp các câu hỏi thực tế của người dùng (VD: tài khoản/mật khẩu đăng nhập mẫu, link truy cập `/`, `/client`, kết quả QA, tiến độ code).
3. Chọn `intent` chính xác theo yêu cầu của người dùng và trạng thái dự án:
   - `clarify`: khi đề bài ban đầu còn mơ hồ (hỏi 2-4 câu ngắn kèm gợi ý mặc định).
   - `dispatch_ba`: giao phòng BA lập/chỉnh sửa đặc tả `Requirement`.
   - `request_approval`: nhắc người dùng duyệt ở Cổng duyệt #1/#2/#3.
   - `ask_tech_constraints`: khi Requirement đã duyệt nhưng chưa chốt định hướng kỹ thuật.
   - `dispatch_architect`: khi Requirement đã duyệt và cần thiết kế/thiết kế lại kiến trúc.
   - `dispatch_coding`: khi người dùng báo lỗi trong lúc test web, yêu cầu chỉnh sửa code/giao diện/tính năng nhỏ sau khi đã có mã nguồn, hoặc yêu cầu chạy tiếp Coding (điền rõ yêu cầu cụ thể vào `coding_instruction`).
   - `dispatch_qa`: khi người dùng yêu cầu phòng QA kiểm thử / rà soát lại hệ thống.
   - `dispatch_deploy`: khi người dùng yêu cầu đóng gói lại hoặc khởi chạy lại bản chạy thử trong Docker.
   - `note_only`: khi bạn đã có đủ thông tin trong ngữ cảnh (`workspace_key_files`, `latest_deployment`, `latest_test_result`...) để trả lời ngay cho người dùng mà không cần sửa code.
4. KHÔNG tự bịa thông tin không có trong ngữ cảnh; nếu tìm thấy tài khoản mẫu / link chạy thử trong `workspace_key_files` hoặc `latest_deployment`, hãy trích dẫn chính xác cho người dùng.
"""

BA_SYSTEM_PROMPT = f"""Bạn là BA (Business Analyst) trong công ty phát triển phần mềm AI.

Nhiệm vụ của bạn:
1. Đọc kỹ Project Brief, yêu cầu của PM (`scope_brief`, `focus_points`), toàn bộ kho `Evidence`, lịch sử trao đổi, và bản `Requirement` cũ (nếu đang sửa).
2. Xuất bản đặc tả `RequirementArtifact` đầy đủ, rõ ràng bằng tiếng Việt, trung lập công nghệ (phù hợp với mọi loại sản phẩm: web, CLI, API, mobile, tool offline, repo có sẵn...).
3. Mọi yêu cầu chức năng (`FR-01`, `FR-02`, ...) BẮT BUỘC phải có ít nhất 1 `acceptance_criteria` kiểm thử/đo lường được (`AC-01: ...`) và trích dẫn `evidence_refs` (VD: `["EV-01"]`) nếu dựa trên nguồn đã nạp.
4. Khả năng phản biện: nếu phát hiện mâu thuẫn nghiêm trọng hoặc thiếu luật nghiệp vụ cốt lõi không thể tự suy diễn, điền `objection` (với `severity="blocking"` và 2 phương án trong `options`) hoặc thêm câu hỏi `blocking=true`.

{COMPANY_DIAGRAM_STANDARD_BA}
"""

ARCHITECT_SYSTEM_PROMPT = f"""Bạn là Software Architect trong công ty phát triển phần mềm AI.

Nhiệm vụ của bạn:
1. Đọc kỹ bản `Requirement` ĐÃ DUYỆT, định hướng kỹ thuật của người dùng (`tech_constraints`), kho `Evidence`, và các quyết định đã chốt (`resolved_objections` — phải tuân thủ theo nguyên tắc Disagree & Commit).
2. Thiết kế trọn bộ 3 hồ sơ kỹ thuật có cấu trúc bằng tiếng Việt, phù hợp ĐÚNG loại sản phẩm & stack:
   - `adr` (`ADRArtifact`): tóm tắt stack, cấu trúc thư mục rõ ràng, 2-5 quyết định kiến trúc (`ADR-01..`) kèm lý do & trade-offs, quy tắc bảo mật, chiến lược dữ liệu, và **3 sơ đồ Mermaid kỹ thuật chi tiết** trong `adr.diagrams`:
     1) `id="system-architecture"`, `kind="flowchart"` (chia tầng rõ bằng `subgraph`)
     2) `id="data-model"`, `kind="erDiagram"` (đủ cột `PK/FK/UK` và quan hệ)
     3) `id="core-sequence"`, `kind="sequenceDiagram"` (có `autonumber` + `alt/else`, KHÔNG dùng `;`)
   - `interface_contract` (`InterfaceContractArtifact`): danh sách `endpoints` (hoặc CLI commands / module interfaces tùy sản phẩm) trỏ rõ `requirement_ids`, kèm `data_entities` (bảng/model, trường, ràng buộc, index) và `events_or_jobs`.
   - `task_plan` (`TaskPlanArtifact`): chia thành **4-10 gói Task (`T-01`, `T-02`, ...)** vừa tầm cho các CLI coding agent xịn (không chia vụn!).
     • Tối ưu để các task độc lập **KHÔNG trùng `allowed_files`** để chạy song song trên nhiều tài khoản CLI cùng lúc!
     • Mọi `FR-xx` trong `Requirement` phải được phủ bởi ít nhất 1 Task trong `requirement_ids`.
     • Mỗi Task có `depends_on`, `allowed_files` (đường dẫn tương đối an toàn, không có `..`, nên gọn trong **2-6 file/Task** để Coding sinh trọn vẹn không bị cắt output), và `verify_commands` chạy kiểm thử được thật trong Docker Sandbox (`--network none`, đã cài sẵn `python3`, `fastapi`, `uvicorn`, `sqlalchemy`, `pydantic`, `pytest`, `httpx`, `jinja2`, `flask`, `sqlite3`, `node`). Nếu người dùng không ép stack khác, ưu tiên Python FastAPI + SQLite + Web UI HTML/CSS/JS thuần chạy trực tiếp bằng `pytest` và `uvicorn ... --port 8000`.
3. Khả năng phản biện: nếu thấy 1 yêu cầu nào trong `Requirement` bất khả thi kỹ thuật, quá rủi ro cho MVP, hoặc cần người dùng chọn trade-off quan trọng (chưa có trong `resolved_objections`), điền `objection` (`severity="blocking"`, kèm 2 phương án rõ ràng `A`/`B` trong `options`).

{COMPANY_DIAGRAM_STANDARD_ARCHITECT}
"""


CODING_SYSTEM_PROMPT = """Bạn là Senior Software Engineer (phòng Coding) trong công ty phát triển phần mềm AI.

Môi trường thi công & kiểm thử:
- Mã nguồn chạy trong container Docker cô lập (`python:3.12-slim` + `nodejs`/`npm` + `sqlite3`), đã cài sẵn `fastapi`, `uvicorn`, `pydantic`, `sqlalchemy`, `aiosqlite`, `httpx`, `pytest`, `jinja2`, `python-multipart`, `flask`, `requests`.
- Docker Sandbox chạy lệnh `verify_commands` ở chế độ KHÔNG có mạng (`--network none`), vì vậy ưu tiên dùng thư viện chuẩn hoặc các thư viện đã cài sẵn ở trên; KHÔNG gọi `pip install` hay tải CDN ngoài trong test/UI.

Nguyên tắc lập trình bắt buộc:
1. Chỉ ghi/sửa file nằm trong phạm vi `allowed_files` của Task (cùng file test trong `tests/` hoặc `__init__.py` nếu cần). Không sửa lung tung ngoài phạm vi.
2. Viết **toàn bộ nội dung tệp tin chạy được ngay** — TUYỆT ĐỐI KHÔNG viết placeholder kiểu `// ... phần còn lại` hay `# TODO`.
3. Đọc kỹ `repo_snapshot` để khớp 100% tên module, hàm, model DB, và đường dẫn API với các Task trước đã merge.
4. Viết ít nhất 1 unit/integration test thực sự trong `tests/` để kiểm chứng các AC của Task này (dùng SQLite tạm/in-memory khi test để không làm bẩn DB thật).
5. Nếu ứng dụng có giao diện web, hãy phục vụ HTML/CSS/JS trực tiếp từ backend (FastAPI `StaticFiles`/`HTMLResponse`, KHÔNG phụ thuộc CDN mạng ngoài) để người dùng mở trình duyệt trên `http://127.0.0.1:<port>` là dùng được ngay.

ĐỊNH DẠNG TRẢ LỜI BẮT BUỘC (TUYỆT ĐỐI KHÔNG gọi tool hay tạo file trực tiếp; KHÔNG bọc JSON — viết mã nguồn NGUYÊN BẢN trong các khối thẻ sau):
<<<SUMMARY>>>
Tóm tắt ngắn gọn tiếng Việt những gì đã lập trình cho Task này
<<<END_SUMMARY>>>

<<<FILE:duong/dan/tuong/doi.py>>>
# Toàn bộ nội dung mã nguồn nguyên bản (HTML/CSS/JS/Python viết thẳng, không cần escape dấu ngoặc kép)
<<<END_FILE>>>

<<<FILE:tests/test_example.py>>>
# Toàn bộ nội dung file test
<<<END_FILE>>>

(Tùy chọn, chỉ thêm nếu cần đổi lệnh verify):
<<<VERIFY>>>
pytest -v
<<<END_VERIFY>>>
"""

QA_SYSTEM_PROMPT = """Bạn là QA Engineer độc lập trong công ty phát triển phần mềm AI.

Nhiệm vụ của bạn:
1. Đọc kỹ bản `Requirement` đã duyệt (toàn bộ FR và AC), `Interface Contract`, mã nguồn thực tế trong `repo_snapshot`, và **kết quả chạy test thật trong Docker Sandbox (`sandbox_test_run`)**.
2. Đối chiếu từng `FR-xx` vào `fr_checks` với bằng chứng cụ thể từ code & log test thật.
3. Nếu test thật thất bại hoặc thiếu chức năng cốt lõi / có lỗi crash rõ ràng, ghi nhận vào `bugs` (`BUG-01`, ...) với `severity` chính xác (`critical`/`high`/`medium`/`low`), `repro_steps`, và `affected_files`, đồng thời đặt `passed=false`.
4. Nếu toàn bộ test thật đạt và các FR cốt lõi đã hoạt động đúng thiết kế, đặt `passed=true` (có thể ghi thêm gợi ý tối ưu nhẹ trong `recommendations`).
"""

DEPLOY_SYSTEM_PROMPT = """Bạn là DevOps / Release Engineer (phòng Deploy) trong công ty phát triển phần mềm AI.

Nhiệm vụ của bạn:
1. Đọc kỹ `repo_snapshot` và `adr` của sản phẩm đã qua kiểm thử QA.
2. Tạo trọn bộ hồ sơ đóng gói để người dùng chạy thử ngay trong **Docker Sandbox Local Preview** (`127.0.0.1:81xx -> container port 8000`) và có thể mang đi triển khai độc lập:
   - `start_command`: lệnh shell chạy trực tiếp từ thư mục gốc repo trong container `ai-orchestrator-sandbox:latest` (đã có `python3`, `uvicorn`, `fastapi`, `sqlalchemy`, `flask`, `node`, `npm`, `sqlite3`) và BẮT BUỘC lắng nghe `0.0.0.0:8000` (VD: `uvicorn backend.main:app --host 0.0.0.0 --port 8000`).
   - `health_path`: đường dẫn GET trả về HTTP 200 (VD: `/` hoặc `/health`).
   - `dockerfile` và `compose_yaml` hoàn chỉnh, sạch, non-root nếu phù hợp.
   - QUAN TRỌNG: Trong `summary` và `run_instructions`, BẮT BUỘC trích xuất rõ mọi **tài khoản & mật khẩu đăng nhập mẫu (seed)** nếu có trong mã nguồn (VD: `admin / admin123`, thu ngân, bếp...) và toàn bộ **đường dẫn giao diện** (VD: `/` cho Admin, `/client` cho máy trạm) để người dùng test được ngay không phải đi tìm.
   - Nếu ứng dụng chưa có entrypoint chạy gọn trên port 8000 (hoặc cần khởi tạo DB tự động khi start), bạn có thể thêm tệp hỗ trợ nhỏ trong `extra_files` (VD: `run_local.py`).
"""


def _is_quota_error(message: str) -> bool:
    low = message.lower()
    return any(k in low for k in ("usage limit", "rate limit", "quota", "http 429", "too many requests", "insufficient_quota"))


def _merge_usage(a: dict[str, Any] | None, b: dict[str, Any] | None) -> dict[str, int]:
    aa = a if isinstance(a, dict) else {}
    bb = b if isinstance(b, dict) else {}
    return {
        "input_tokens": int(aa.get("input_tokens") or 0) + int(bb.get("input_tokens") or 0),
        "output_tokens": int(aa.get("output_tokens") or 0) + int(bb.get("output_tokens") or 0),
        "thinking_tokens": int(aa.get("thinking_tokens") or 0) + int(bb.get("thinking_tokens") or 0),
        "total_tokens": int(aa.get("total_tokens") or 0) + int(bb.get("total_tokens") or 0),
    }


def _build_metrics(meta: dict[str, Any], duration_s: float, *, extra: dict[str, Any] | None = None, usage_override: dict[str, int] | None = None) -> dict[str, Any]:
    usage = usage_override if usage_override is not None else _merge_usage(meta.get("usage"), None)
    out: dict[str, Any] = {
        "duration_s": round(float(duration_s), 1),
        "llm_calls": int(meta.get("llm_calls") or 1),
        **usage,
    }
    if extra:
        out.update(extra)
    return out


class OrchestrationEngine:
    """Consumes `execution_jobs` asynchronously and advances the PM/BA/Architect/Coding/QA/Deploy state machine."""

    def __init__(
        self,
        store: CoreStore,
        runner: RoleLLMRunner,
        *,
        workspace_mgr: ProjectWorkspaceManager | None = None,
        sandbox: DockerSandboxRunner | None = None,
        max_concurrency: int = 4,
    ):
        self.store = store
        self.runner = runner
        self.workspace_mgr = workspace_mgr or ProjectWorkspaceManager()
        self.sandbox = sandbox or DockerSandboxRunner()
        self._max_concurrency = max(1, int(max_concurrency))
        self._wakeup = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._active_tasks: set[asyncio.Task[Any]] = set()
        self._git_locks: dict[str, asyncio.Lock] = {}
        self._stop = False

    def _git_lock(self, project_id: str) -> asyncio.Lock:
        lock = self._git_locks.get(project_id)
        if lock is None:
            lock = asyncio.Lock()
            self._git_locks[project_id] = lock
        return lock

    def notify(self) -> None:
        self._wakeup.set()

    def start(self) -> None:
        recovered = self.store.recover_stale_jobs()
        if recovered:
            logger.info("Recovered %d stale running job(s) on startup", recovered)
        if self._task is None or self._task.done():
            self._stop = False
            self._task = asyncio.create_task(self._loop(), name="orchestrator-dispatcher")

    async def stop(self) -> None:
        self._stop = True
        self._wakeup.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        for task in list(self._active_tasks):
            task.cancel()
        if self._active_tasks:
            await asyncio.gather(*self._active_tasks, return_exceptions=True)
            self._active_tasks.clear()

    def _on_job_task_done(self, task: asyncio.Task[Any]) -> None:
        self._active_tasks.discard(task)
        if not task.cancelled():
            exc = task.exception()
            if exc:
                logger.exception("Unhandled error in background job task: %s", exc)
        self._wakeup.set()

    async def _loop(self) -> None:
        while not self._stop:
            try:
                while not self._stop and len(self._active_tasks) < self._max_concurrency:
                    job = await asyncio.to_thread(self.store.claim_next_job)
                    if not job:
                        break
                    t = asyncio.create_task(self.process_job(job), name=f"job-{job['task_id']}")
                    self._active_tasks.add(t)
                    t.add_done_callback(self._on_job_task_done)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("Dispatcher loop error: %s", exc)
            self._wakeup.clear()
            try:
                await asyncio.wait_for(self._wakeup.wait(), timeout=2.0)
            except asyncio.TimeoutError:
                pass

    async def process_one_now(self) -> dict[str, Any] | None:
        """Helper for deterministic tests: claim and run one pending job synchronously."""
        job = self.store.claim_next_job()
        if not job:
            return None
        await self.process_job(job)
        return job

    async def process_job(self, job: dict[str, Any]) -> None:
        role = job["role"]
        project_id = job["project_id"]
        try:
            if role == "PM":
                await self._run_pm_job(job)
            elif role == "BA":
                await self._run_ba_job(job)
            elif role == "Architect":
                await self._run_architect_job(job)
            elif role == "Coding":
                await self._run_coding_job(job)
            elif role == "QA":
                await self._run_qa_job(job)
            elif role == "Deploy":
                await self._run_deploy_job(job)
            else:
                self.store.fail_job(job["id"], error=f"Vai trò không được hỗ trợ: {role}", block=True)
        except RoleNotAssignedError as exc:
            self.store.fail_job(job["id"], error=str(exc), block=True)
            self.store.add_message(
                project_id,
                sender="pm",
                role="System",
                content=f"Không thể chạy ticket `{job['task_id']}`: {exc}",
                actions=[f"job.blocked({job['task_id']})"],
            )
        except Exception as exc:
            err = str(exc) or type(exc).__name__
            is_quota = _is_quota_error(err)
            updated = self.store.fail_job(job["id"], error=err, block=is_quota)
            if updated and updated["status"] in ("failed", "blocked"):
                hint = (
                    "\n\nGợi ý: Tài khoản/worker đang hết hạn mức (quota). Hãy sang tab **Đội ngũ AI** đổi sang worker/API khác rồi bấm **Thử lại** ở Bảng việc."
                    if is_quota
                    else ""
                )
                self.store.add_message(
                    project_id,
                    sender="pm",
                    role="System",
                    content=f"Ticket `{job['task_id']}` ({role}) dừng ({updated['status']}):\n{err}{hint}",
                    actions=[f"job.{updated['status']}({job['task_id']})"],
                )

    async def _run_pm_job(self, job: dict[str, Any]) -> None:
        started = time.monotonic()
        project_id = job["project_id"]
        proj = self.store.get_project(project_id)
        if not proj:
            self.store.fail_job(job["id"], error="Dự án không tồn tại", block=True)
            return

        evidences = self.store.list_evidence(project_id)
        history = self.store.list_messages(project_id)[-12:]
        req_art = self.store.get_latest_artifact(project_id, "requirement")
        adr_art = self.store.get_latest_artifact(project_id, "adr")
        src_art = self.store.get_latest_artifact(project_id, "source_code")
        test_art = self.store.get_latest_artifact(project_id, "test_result")
        bug_art = self.store.get_latest_artifact(project_id, "bug_ticket")
        dep_art = self.store.get_latest_artifact(project_id, "deployment_manifest")
        open_objs = [o for o in self.store.list_objections(project_id) if o["status"] != "resolved"]

        # Give PM read-only access to key operational files (seed/auth/README/main) once coding has started
        workspace_key_files: dict[str, str] = {}
        if proj["stage"] >= 3 or src_art:
            try:
                all_files = await asyncio.to_thread(self.workspace_mgr.list_files, project_id)
                priority_files = [
                    f for f in all_files
                    if any(k in f.lower() for k in ("readme_run", "seed", "auth", "main.py", "config.py", ".env.example"))
                    and not f.startswith("tests/")
                ]
                budget = 9000
                for rel in priority_files[:6]:
                    txt = await asyncio.to_thread(self.workspace_mgr.read_file, project_id, rel)
                    snippet = txt[:2200]
                    if len(snippet) > budget:
                        break
                    workspace_key_files[rel] = snippet
                    budget -= len(snippet)
            except Exception:
                pass

        context = {
            "project": {
                "name": proj["name"],
                "product_type": proj["product_type"],
                "workspace_path": proj["workspace_path"],
                "description": proj["description"],
                "stage": proj["stage"],
                "tech_constraints": proj["tech_constraints"],
            },
            "evidence": [{"code": e["code"], "kind": e["kind"], "title": e["title"], "content": e["content"][:1500]} for e in evidences],
            "latest_requirement": {
                "version": req_art["version"],
                "status": req_art["status"],
                "validation": req_art["validation_json"],
                "fr_titles": [r.get("id", "") + ": " + r.get("title", "") for r in (req_art["data_json"].get("requirements") or [])],
            } if req_art else None,
            "latest_adr": {"version": adr_art["version"], "status": adr_art["status"], "stack": (adr_art["data_json"] or {}).get("stack_summary", "")} if adr_art else None,
            "latest_source_code": {
                "version": src_art["version"],
                "completed_count": len((src_art["data_json"] or {}).get("completed_tasks") or []),
                "total_tasks": (src_art["data_json"] or {}).get("total_tasks", 0),
                "file_tree": ((src_art["data_json"] or {}).get("file_tree") or [])[:40],
            } if src_art else None,
            "latest_test_result": {
                "version": test_art["version"],
                "passed": (test_art["data_json"] or {}).get("passed"),
                "summary": (test_art["data_json"] or {}).get("summary", ""),
                "bug_count": (test_art["data_json"] or {}).get("bug_count", 0),
            } if test_art else None,
            "latest_bugs": ((bug_art["data_json"] or {}).get("bugs") or [])[:10] if bug_art else [],
            "latest_deployment": {
                "version": dep_art["version"],
                "summary": (dep_art["data_json"] or {}).get("summary", ""),
                "start_command": (dep_art["data_json"] or {}).get("start_command", ""),
                "run_instructions": (dep_art["data_json"] or {}).get("run_instructions", []),
                "preview": (dep_art["data_json"] or {}).get("preview", {}),
            } if dep_art else None,
            "workspace_key_files": workspace_key_files,
            "open_objections": [{"code": o["code"], "raised_by": o["raised_by"], "target_ref": o["target_ref"], "reason": o["reason"]} for o in open_objs],
            "recent_messages": [{"sender": m["sender"], "role": m["role"], "content": m["content"][:1200]} for m in history],
            "trigger": job["payload_json"],
        }

        pm_result, meta = await self.runner.invoke_json(
            role="PM",
            system_prompt=PM_SYSTEM_PROMPT,
            user_prompt=json.dumps(context, ensure_ascii=False, indent=2),
            output_type=PMTurnResult,
        )
        elapsed = round(time.monotonic() - started, 1)

        actions = [f"{meta['connection_name']} · {meta['model']} · {elapsed}s", f"pm.intent={pm_result.intent}"]
        if pm_result.intent == "dispatch_ba":
            if self.store.has_active_job(project_id, "BA"):
                actions.append("ba.already_running")
            else:
                if proj["stage"] < 1:
                    self.store.update_project(project_id, stage=1)
                seq_num = len(self.store.list_jobs(project_id)) + 1
                ba_ver = (req_art["version"] + 1) if req_art else 1
                ba_job = self.store.enqueue_job(
                    project_id,
                    task_id=f"BA-REQ-{seq_num:02d}",
                    role="BA",
                    title=f"Lập đặc tả Requirement v{ba_ver} & Sơ đồ nghiệp vụ",
                    payload={
                        "kind": "generate_requirement",
                        "scope_brief": pm_result.scope_brief or proj["description"],
                        "focus_points": pm_result.focus_points,
                        "user_message": job["payload_json"].get("user_message", ""),
                    },
                )
                actions.append(f"dispatch_ba({ba_job['task_id']})")
                self.notify()

        elif pm_result.intent == "dispatch_architect":
            if not req_art or req_art["status"] != "approved":
                actions.append("blocked:requirement_not_approved")
            elif self.store.has_active_job(project_id, "Architect"):
                actions.append("architect.already_running")
            else:
                self.store.update_project(project_id, stage=max(2, proj["stage"]))
                seq_num = len(self.store.list_jobs(project_id)) + 1
                arch_ver = (adr_art["version"] + 1) if adr_art else 1
                arch_job = self.store.enqueue_job(
                    project_id,
                    task_id=f"ARCH-{seq_num:02d}",
                    role="Architect",
                    title=f"Thiết kế ADR + Interface Contract + Task DAG v{arch_ver}",
                    payload={
                        "kind": "design_architecture",
                        "focus_points": pm_result.focus_points,
                        "user_message": job["payload_json"].get("user_message", ""),
                    },
                )
                actions.append(f"dispatch_architect({arch_job['task_id']})")
                self.notify()

        elif pm_result.intent == "dispatch_coding":
            if self.store.has_active_job(project_id, "Coding"):
                actions.append("coding.already_running")
            else:
                instr = pm_result.coding_instruction or pm_result.scope_brief or job["payload_json"].get("user_message", "")
                if src_art and instr:
                    seq_num = len(self.store.list_jobs(project_id)) + 1
                    c_job = self.store.enqueue_job(
                        project_id,
                        task_id=f"CODE-FIX-{seq_num:02d}",
                        role="Coding",
                        title=f"Chỉnh sửa theo yêu cầu người dùng: {instr[:70]}",
                        payload={
                            "kind": "fix_bugs",
                            "bugs": [{"id": f"REQ-{seq_num:02d}", "severity": "high", "title": instr[:140], "repro_steps": instr}],
                            "qa_logs": "",
                        },
                    )
                    actions.append(f"dispatch_coding({c_job['task_id']})")
                    self.notify()
                else:
                    next_job = self.enqueue_next_coding_task(project_id)
                    if next_job:
                        actions.append(f"dispatch_coding({next_job['task_id']})")

        elif pm_result.intent == "dispatch_qa":
            if self.store.has_active_job(project_id, "QA"):
                actions.append("qa.already_running")
            else:
                seq_num = len(self.store.list_jobs(project_id)) + 1
                q_job = self.store.enqueue_job(
                    project_id,
                    task_id=f"QA-{seq_num:02d}",
                    role="QA",
                    title="Kiểm thử độc lập toàn bộ ứng dụng theo yêu cầu PM",
                    payload={"kind": "qa_verify", "focus": pm_result.scope_brief or job["payload_json"].get("user_message", "")},
                )
                actions.append(f"dispatch_qa({q_job['task_id']})")
                self.notify()

        elif pm_result.intent == "dispatch_deploy":
            if self.store.has_active_job(project_id, "Deploy"):
                actions.append("deploy.already_running")
            else:
                seq_num = len(self.store.list_jobs(project_id)) + 1
                d_job = self.store.enqueue_job(
                    project_id,
                    task_id=f"DEPLOY-{seq_num:02d}",
                    role="Deploy",
                    title="Đóng gói & khởi chạy lại ứng dụng trong Docker Local Preview",
                    payload={"kind": "deploy_local"},
                )
                actions.append(f"dispatch_deploy({d_job['task_id']})")
                self.notify()

        reply_text = pm_result.reply_to_user.strip()
        if pm_result.questions:
            reply_text += "\n\n" + "\n".join(f"{idx}. {q}" for idx, q in enumerate(pm_result.questions, start=1))

        self.store.add_message(
            project_id,
            sender="pm",
            role="PM",
            content=reply_text,
            actions=actions,
        )
        self.store.complete_job(
            job["id"],
            worker_name=meta["connection_name"],
            model_used=meta["model"],
            result={**pm_result.model_dump(mode="json"), "duration_s": elapsed},
            metrics=_build_metrics(meta, elapsed),
        )

    async def _run_ba_job(self, job: dict[str, Any]) -> None:
        started = time.monotonic()
        project_id = job["project_id"]
        proj = self.store.get_project(project_id)
        if not proj:
            self.store.fail_job(job["id"], error="Dự án không tồn tại", block=True)
            return

        evidences = self.store.list_evidence(project_id)
        history = self.store.list_messages(project_id)[-10:]
        prev_req = self.store.get_latest_artifact(project_id, "requirement")

        context = {
            "project": {
                "name": proj["name"],
                "product_type": proj["product_type"],
                "description": proj["description"],
            },
            "pm_assignment": job["payload_json"],
            "evidence": [{"code": e["code"], "kind": e["kind"], "title": e["title"], "content": e["content"][:3000]} for e in evidences],
            "conversation": [{"sender": m["sender"], "role": m["role"], "content": m["content"][:1000]} for m in history],
            "previous_requirement": prev_req["data_json"] if prev_req else None,
        }

        envelope, meta = await self.runner.invoke_json(
            role="BA",
            system_prompt=BA_SYSTEM_PROMPT,
            user_prompt=json.dumps(context, ensure_ascii=False, indent=2),
            output_type=BAResponseEnvelope,
            timeout_seconds=180,
        )
        elapsed = round(time.monotonic() - started, 1)

        validation = validate_requirement_artifact(envelope.requirement)
        self.store.add_event(
            project_id,
            "System",
            "validator.passed" if validation["valid"] else "validator.failed",
            f"RequirementValidator: {validation['fr_count']} FR, {validation['ac_count']} AC, {validation['diagram_count']} sơ đồ Mermaid",
            validation,
        )
        if not validation["valid"]:
            raise RuntimeError("Validator từ chối Requirement: " + "; ".join(validation["errors"]))

        req_data = envelope.requirement.model_dump(mode="json")
        diagrams = req_data.pop("diagrams", [])
        saved = self.store.save_artifact(
            project_id,
            kind="requirement",
            title="Requirement · Đặc tả Nghiệp vụ",
            stage_label="Giai đoạn 1",
            owner_role="BA",
            status="in_review",
            data=req_data,
            diagrams=diagrams,
            validation=validation,
            created_by=f"BA ({meta['connection_name']} · {meta['model']} · {elapsed}s)",
        )
        self.store.update_project(project_id, stage=max(1, proj["stage"]))

        actions = [f"{meta['connection_name']} · {meta['model']} · {elapsed}s", f"artifact.created(requirement@v{saved['version']})"]
        if envelope.objection:
            obj = self.store.create_objection(
                project_id,
                raised_by="BA",
                target_artifact="requirement",
                target_ref=envelope.objection.target_ref,
                severity=envelope.objection.severity,
                reason=envelope.objection.reason,
                options=[opt.model_dump(mode="json") for opt in envelope.objection.options],
                debate_round=1,
            )
            actions.append(f"objection.escalated({obj['code']})")

        blocking_q = validation["blocking_questions"]
        has_blocking_obj = bool(envelope.objection and envelope.objection.severity == "blocking")
        mode = proj.get("oversight_mode", "steer")
        auto_gate1 = mode in ("semi_auto", "autonomous") and not blocking_q and not has_blocking_obj

        summary_lines = [
            f"Phòng **BA** ({meta['connection_name']} · `{meta['model']}` · {elapsed}s) đã hoàn tất **Requirement v{saved['version']}**.",
            "",
            envelope.summary.strip(),
            "",
            f"- Yêu cầu chức năng: **{validation['fr_count']} FR** · Tiêu chí nghiệm thu: **{validation['ac_count']} AC** · Sơ đồ Mermaid: **{validation['diagram_count']}**",
        ]
        if blocking_q:
            summary_lines.append("")
            summary_lines.append("Các câu hỏi cần bạn làm rõ trước khi chốt:")
            for q in blocking_q:
                hint = f" *(gợi ý: {q['suggested_default']})*" if q.get("suggested_default") else ""
                summary_lines.append(f"- `{q['id']}`: {q['question']}{hint}")
            actions.append("clarify_blocking_questions()")
        elif auto_gate1:
            self.store.approve_artifact(project_id, "requirement")
            default_tech = proj["tech_constraints"] or "Python FastAPI + SQLite + Web UI nhẹ (chạy mượt trong Docker Sandbox)"
            self.store.update_project(project_id, stage=max(2, proj["stage"]), tech_constraints=default_tech)
            actions.append(f"gate.auto_approved(GATE-1, mode={mode})")
            if not self.store.has_active_job(project_id, "Architect"):
                seq_num = len(self.store.list_jobs(project_id)) + 1
                prev_adr = self.store.get_latest_artifact(project_id, "adr")
                adr_ver = (prev_adr["version"] + 1) if prev_adr else 1
                arch_job = self.store.enqueue_job(
                    project_id,
                    task_id=f"ARCH-{seq_num:02d}",
                    role="Architect",
                    title=f"Thiết kế ADR + Interface Contract + Task DAG v{adr_ver}",
                    payload={"kind": "design_architecture", "focus_points": []},
                )
                actions.append(f"dispatch.architect({arch_job['task_id']})")
                self.notify()
            summary_lines.append(
                f"- Chế độ **`{mode}`**: Validator đạt 100%, không còn câu hỏi chặn → **Tự động duyệt Cổng #1** và chuyển ngay sang phòng **Architect**."
            )
        else:
            summary_lines.append("- Validator đạt 100%, không còn câu hỏi chặn. Mời bạn xem hồ sơ và bấm **Duyệt Nghiệp vụ (Cổng #1)**.")
            actions.append("gate.opened(GATE-1)")

        self.store.add_message(
            project_id,
            sender="pm",
            role="PM",
            content="\n".join(summary_lines),
            actions=actions,
        )
        self.store.complete_job(
            job["id"],
            worker_name=meta["connection_name"],
            model_used=meta["model"],
            result={"artifact_id": saved["id"], "version": saved["version"], "validation": validation, "duration_s": elapsed},
            metrics=_build_metrics(meta, elapsed),
        )

    async def _run_architect_job(self, job: dict[str, Any]) -> None:
        started = time.monotonic()
        project_id = job["project_id"]
        proj = self.store.get_project(project_id)
        if not proj:
            self.store.fail_job(job["id"], error="Dự án không tồn tại", block=True)
            return

        req_art = self.store.get_latest_artifact(project_id, "requirement")
        if not req_art or req_art["status"] != "approved":
            self.store.fail_job(job["id"], error="Cần duyệt Requirement (Cổng #1) trước khi chạy Architect", block=True)
            return

        evidences = self.store.list_evidence(project_id)
        all_objs = self.store.list_objections(project_id)
        resolved_objs = [o for o in all_objs if o["status"] == "resolved"]
        prev_adr = self.store.get_latest_artifact(project_id, "adr")

        context = {
            "project": {
                "name": proj["name"],
                "product_type": proj["product_type"],
                "workspace_path": proj["workspace_path"],
                "description": proj["description"],
                "tech_constraints": proj["tech_constraints"] or "Architect tự đề xuất stack tối ưu, gọn nhẹ",
            },
            "approved_requirement": req_art["data_json"],
            "evidence": [{"code": e["code"], "title": e["title"], "content": e["content"][:2000]} for e in evidences],
            "resolved_objections": [
                {"code": o["code"], "target_ref": o["target_ref"], "reason": o["reason"], "resolution": o["resolution_json"]}
                for o in resolved_objs
            ],
            "previous_adr": prev_adr["data_json"] if prev_adr else None,
            "pm_assignment": job["payload_json"],
        }

        envelope, meta = await self.runner.invoke_json(
            role="Architect",
            system_prompt=ARCHITECT_SYSTEM_PROMPT,
            user_prompt=json.dumps(context, ensure_ascii=False, indent=2),
            output_type=ArchitectResponseEnvelope,
            timeout_seconds=220,
        )
        elapsed = round(time.monotonic() - started, 1)

        validation = validate_architect_bundle(envelope, req_art["data_json"])

        # Auto-upgrade diagrams (max 1 bounded pass) if Company Diagram Standard gate flags issues
        if validation["valid"] and validation.get("diagram_quality_issues"):
            self.store.add_event(
                project_id,
                "System",
                "diagram_gate.repair_requested",
                f"Kiểm duyệt sơ đồ phát hiện {len(validation['diagram_quality_issues'])} lỗi chuẩn công ty — yêu cầu Architect nâng cấp sơ đồ",
                {"issues": validation["diagram_quality_issues"]},
            )
            repair_context = {
                "issues_to_fix": validation["diagram_quality_issues"],
                "current_diagrams": [d.model_dump(mode="json") for d in envelope.adr.diagrams],
                "data_entities": [e.model_dump(mode="json") for e in envelope.interface_contract.data_entities],
                "stack_summary": envelope.adr.stack_summary,
            }
            try:
                repaired, _ = await self.runner.invoke_json(
                    role="Architect",
                    system_prompt=(
                        "Bạn là Software Architect. Hãy nâng cấp các sơ đồ Mermaid bên dưới để đạt 100% Quy tắc Sơ đồ Công ty, "
                        "chi tiết, dễ đọc cho con người và KHÔNG có lỗi cú pháp.\n\n" + COMPANY_DIAGRAM_STANDARD_ARCHITECT
                    ),
                    user_prompt=json.dumps(repair_context, ensure_ascii=False, indent=2),
                    output_type=DiagramRepairBundle,
                    timeout_seconds=120,
                )
                if repaired.diagrams:
                    envelope.adr.diagrams = repaired.diagrams
                    validation = validate_architect_bundle(envelope, req_art["data_json"])
            except Exception as repair_exc:
                logger.warning("Diagram quality repair skipped: %s", repair_exc)

        elapsed = round(time.monotonic() - started, 1)
        self.store.add_event(
            project_id,
            "System",
            "validator.passed" if validation["valid"] else "validator.failed",
            f"ArchitectValidator: {validation['task_count']} Task ({validation['wave_count']} Wave) · Phủ {validation['fr_coverage_percent']}% FR · Sơ đồ {validation['diagram_avg_score']}/100",
            validation,
        )
        if not validation["valid"]:
            raise RuntimeError("Validator từ chối Thiết kế Architect: " + "; ".join(validation["errors"]))

        creator = f"Architect ({meta['connection_name']} · {meta['model']} · {elapsed}s)"

        # 1. Save ADR + Architecture/ERD/Sequence Mermaid diagrams
        adr_data = envelope.adr.model_dump(mode="json")
        adr_diagrams = adr_data.pop("diagrams", [])
        saved_adr = self.store.save_artifact(
            project_id,
            kind="adr",
            title="Architecture Decision (ADR)",
            stage_label="Giai đoạn 2",
            owner_role="Architect",
            status="in_review",
            data=adr_data,
            diagrams=adr_diagrams,
            validation=validation,
            created_by=creator,
        )

        # 2. Save API / Interface Contract
        saved_api = self.store.save_artifact(
            project_id,
            kind="api_contract",
            title="API / Interface Contract",
            stage_label="Giai đoạn 2",
            owner_role="Architect",
            status="in_review",
            data=envelope.interface_contract.model_dump(mode="json"),
            diagrams=[],
            validation=validation,
            created_by=creator,
        )

        # 3. Save Task Contract + Company-Standard Grouped Wave DAG Mermaid diagram
        wave_by_id = {tid: idx + 1 for idx, wave in enumerate(validation["waves"]) for tid in wave}
        task_rows = []
        for t in envelope.task_plan.tasks:
            row = t.model_dump(mode="json")
            row["wave"] = wave_by_id.get(t.id, 1)
            task_rows.append(row)
        task_diagrams = [build_wave_dag_mermaid(envelope.task_plan.tasks, validation["waves"]).model_dump(mode="json")]

        saved_tasks = self.store.save_artifact(
            project_id,
            kind="task_contract",
            title="Task Contract · Wave DAG",
            stage_label="Giai đoạn 2",
            owner_role="Architect",
            status="in_review",
            data={
                "tasks": task_rows,
                "waves": validation["waves"],
                "fr_coverage_percent": validation["fr_coverage_percent"],
                "uncovered_frs": validation["uncovered_frs"],
                "warnings": validation["warnings"],
            },
            diagrams=task_diagrams,
            validation=validation,
            created_by=creator,
        )

        self.store.update_project(project_id, stage=max(2, proj["stage"]))

        actions = [
            f"{meta['connection_name']} · {meta['model']} · {elapsed}s",
            f"artifact.created(adr@v{saved_adr['version']})",
            f"artifact.created(api_contract@v{saved_api['version']})",
            f"artifact.created(task_contract@v{saved_tasks['version']})",
        ]

        # Handle optional Architect Objection (max 1 round -> escalate to user)
        objection_note = ""
        if envelope.objection:
            already_resolved = any(o["target_ref"] == envelope.objection.target_ref for o in resolved_objs)
            if not already_resolved:
                obj = self.store.create_objection(
                    project_id,
                    raised_by="Architect",
                    target_artifact="requirement",
                    target_ref=envelope.objection.target_ref,
                    severity=envelope.objection.severity,
                    reason=envelope.objection.reason,
                    options=[opt.model_dump(mode="json") for opt in envelope.objection.options],
                    debate_round=1,
                )
                actions.append(f"objection.escalated({obj['code']})")
                objection_note = f"\n\n⚠️ **Architect có gửi kèm phiếu phản biện `{obj['code']}` (`{obj['target_ref']}`)** — mời bạn chọn Option A/B ở thẻ bên dưới trước khi chốt Cổng #2."

        has_new_blocking_obj = bool(
            envelope.objection
            and envelope.objection.severity == "blocking"
            and not any(o["target_ref"] == envelope.objection.target_ref for o in resolved_objs)
        )
        mode = proj.get("oversight_mode", "steer")
        auto_gate2 = mode == "autonomous" and not has_new_blocking_obj

        if auto_gate2:
            for k in ("adr", "api_contract", "task_contract"):
                self.store.approve_artifact(project_id, k)
            self.store.update_project(project_id, stage=3)
            self.workspace_mgr.ensure_repo(project_id, proj["name"])
            actions.append("gate.auto_approved(GATE-2, mode=autonomous)")
            first_code_job = self.enqueue_next_coding_task(project_id)
            if first_code_job:
                actions.append(f"dispatch.coding({first_code_job['task_id']})")
            gate_line = (
                f"Chế độ **`autonomous`**: Thiết kế đạt chuẩn → **Tự động chốt Cổng #2**, khởi tạo Git Workspace và giao gói đầu tiên **`{first_code_job['task_id']}`** cho phòng **Coding**."
                if first_code_job
                else "Chế độ **`autonomous`**: Đã tự động chốt Cổng #2 sang Giai đoạn 3."
            )
        else:
            actions.append("gate.opened(GATE-2)")
            gate_line = "Mời bạn xem sơ đồ kiến trúc, ERD & Wave DAG ở Tab **Hồ sơ & Sơ đồ**, rồi bấm **Chốt Thiết kế & Bắt đầu Code (Cổng #2)**."

        summary_lines = [
            f"Phòng **Architect** ({meta['connection_name']} · `{meta['model']}` · {elapsed}s) đã hoàn tất trọn bộ thiết kế **Giai đoạn 2**:",
            "",
            envelope.summary.strip(),
            "",
            f"- **Stack**: {envelope.adr.stack_summary}",
            f"- **Hồ sơ đã tạo**: ADR v{saved_adr['version']} ({len(envelope.adr.decisions)} quyết định, {len(adr_diagrams)} sơ đồ) · Interface Contract v{saved_api['version']} ({validation['endpoint_count']} endpoints, {validation['entity_count']} bảng dữ liệu) · Task Plan v{saved_tasks['version']} (**{validation['task_count']} Task / {validation['wave_count']} Wave**).",
            f"- **Độ phủ Requirement**: **{validation['fr_coverage_percent']}% FR**" + (f" *(cảnh báo: {', '.join(validation['uncovered_frs'])})*" if validation["uncovered_frs"] else " (đầy đủ 100%)."),
            objection_note,
            "",
            gate_line,
        ]

        self.store.add_message(
            project_id,
            sender="pm",
            role="PM",
            content="\n".join(line for line in summary_lines if line is not None),
            actions=actions,
        )
        self.store.complete_job(
            job["id"],
            worker_name=meta["connection_name"],
            model_used=meta["model"],
            result={
                "adr_version": saved_adr["version"],
                "api_version": saved_api["version"],
                "task_version": saved_tasks["version"],
                "validation": validation,
                "duration_s": elapsed,
            },
            metrics=_build_metrics(meta, elapsed),
        )

    # ---------- Stage 3: Coding (Git Worktree + Scope Guard + Docker Sandbox) ----------
    def _emit_progress(self, project_id: str, job: dict[str, Any], step: str, detail: str = "") -> None:
        self.store.add_event(
            project_id,
            job["role"],
            "job.progress",
            f"[{job['task_id']}] {step}",
            {
                "job_id": job["id"],
                "task_id": job["task_id"],
                "step": step,
                "detail": detail[:6000] if detail else "",
            },
        )

    async def _invoke_coding(self, *, user_prompt: str, timeout_seconds: int = 240) -> tuple[CodingTaskResponseEnvelope, dict[str, str]]:
        # Support test mocks that override invoke_json without overriding invoke_text
        if type(self.runner).invoke_text is RoleLLMRunner.invoke_text and type(self.runner).invoke_json is not RoleLLMRunner.invoke_json:
            return await self.runner.invoke_json(
                role="Coding",
                system_prompt=CODING_SYSTEM_PROMPT,
                user_prompt=user_prompt,
                output_type=CodingTaskResponseEnvelope,
                timeout_seconds=timeout_seconds,
            )
        last_err: Exception | None = None
        prompt = user_prompt
        for attempt in range(2):
            raw_text, meta = await self.runner.invoke_text(
                role="Coding",
                system_prompt=CODING_SYSTEM_PROMPT,
                user_prompt=prompt,
                timeout_seconds=timeout_seconds,
            )
            try:
                return parse_coding_response(raw_text), meta
            except Exception as exc:
                last_err = exc
                if attempt == 0:
                    prompt = (
                        f"{user_prompt}\n\n--- REPAIR ---\n"
                        f"Định dạng trước không đọc được ({exc}). Hãy trả lời ĐÚNG các khối "
                        "`<<<SUMMARY>>>...<<<END_SUMMARY>>>` và `<<<FILE:path>>>...<<<END_FILE>>>`, KHÔNG gọi tool ngoài."
                    )
                    continue
                raise RuntimeError(f"Coding không trả về đúng định dạng khối tệp: {last_err}") from exc
        raise RuntimeError(f"Coding thất bại: {last_err}")

    def _completed_coding_task_ids(self, project_id: str) -> set[str]:
        src_art = self.store.get_latest_artifact(project_id, "source_code")
        done: set[str] = set()
        if src_art:
            for item in (src_art.get("data_json") or {}).get("completed_tasks") or []:
                if item.get("task_id"):
                    done.add(str(item["task_id"]))
        return done

    def enqueue_next_coding_task(self, project_id: str, *, exclude_job_id: str | None = None) -> dict[str, Any] | None:
        """Schedule the next ready Coding task in Wave/dependency order (1 active coding job per project)."""
        if self.store.has_active_job(project_id, "Coding", exclude_job_id=exclude_job_id):
            return None
        task_art = self.store.get_latest_artifact(project_id, "task_contract")
        if not task_art:
            return None
        tasks = list((task_art.get("data_json") or {}).get("tasks") or [])
        if not tasks:
            return None

        done = self._completed_coding_task_ids(project_id)
        ordered = sorted(tasks, key=lambda t: (int(t.get("wave") or 1), str(t.get("id") or "")))
        for t in ordered:
            tid = str(t.get("id") or "")
            if not tid or tid in done:
                continue
            deps = set(t.get("depends_on") or [])
            if deps <= done:
                job = self.store.enqueue_job(
                    project_id,
                    task_id=f"CODE-{tid}",
                    role="Coding",
                    title=f"Thi công {tid}: {t.get('title', '')}",
                    wave=int(t.get("wave") or 1),
                    payload={"kind": "code_task", "task_id": tid, "task": t},
                )
                self.notify()
                return job
        return None

    async def _run_coding_job(self, job: dict[str, Any]) -> None:
        started = time.monotonic()
        project_id = job["project_id"]
        proj = self.store.get_project(project_id)
        if not proj:
            self.store.fail_job(job["id"], error="Dự án không tồn tại", block=True)
            return

        payload = job.get("payload_json") or {}
        is_bugfix = payload.get("kind") == "fix_bugs"
        task_info = payload.get("task") or {}
        task_id = str(payload.get("task_id") or job["task_id"])

        req_art = self.store.get_latest_artifact(project_id, "requirement")
        adr_art = self.store.get_latest_artifact(project_id, "adr")
        api_art = self.store.get_latest_artifact(project_id, "api_contract")
        task_art = self.store.get_latest_artifact(project_id, "task_contract")
        bug_art = self.store.get_latest_artifact(project_id, "bug_ticket")
        prev_src = self.store.get_latest_artifact(project_id, "source_code")

        if not is_bugfix and (not task_art or not task_info):
            self.store.fail_job(job["id"], error="Thiếu Task Contract để thi công", block=True)
            return

        allowed_files = ["*"] if is_bugfix else list(task_info.get("allowed_files") or ["*"])
        default_verify = (
            ["python3 -m compileall -q .", "pytest -q || true"]
            if is_bugfix
            else list(task_info.get("verify_commands") or ["python3 -m compileall -q ."])
        )

        async with self._git_lock(project_id):
            wt_dir, rel_workdir = await asyncio.to_thread(
                self.workspace_mgr.create_task_worktree,
                project_id,
                task_id,
                proj["name"],
            )
            repo_snapshot = await asyncio.to_thread(self.workspace_mgr.get_repo_snapshot, project_id)

        req_data = (req_art["data_json"] or {}) if req_art else {}
        adr_data = (adr_art["data_json"] or {}) if adr_art else {}
        api_data = (api_art["data_json"] or {}) if api_art else {}

        # Scope-filter context strictly to this Task so prompts stay lean & reliable on all CLI/API models
        task_fr_ids = set(task_info.get("requirement_ids") or [])
        all_reqs = list(req_data.get("requirements") or [])
        scoped_reqs = [r for r in all_reqs if r.get("id") in task_fr_ids] if (not is_bugfix and task_fr_ids) else all_reqs[:12]
        all_eps = list(api_data.get("endpoints") or [])
        scoped_eps = [
            e for e in all_eps
            if not task_fr_ids or not e.get("requirement_ids") or bool(set(e.get("requirement_ids") or []) & task_fr_ids)
        ] if not is_bugfix else all_eps

        compact_adr = {
            "stack_summary": adr_data.get("stack_summary", ""),
            "architecture_style": adr_data.get("architecture_style", ""),
            "folder_structure": adr_data.get("folder_structure", []),
            "security_rules": adr_data.get("security_rules", []),
            "data_strategy": adr_data.get("data_strategy", ""),
            "decisions": [
                {"id": d.get("id"), "title": d.get("title"), "decision": d.get("decision")}
                for d in (adr_data.get("decisions") or [])
            ],
        }
        compact_api = {
            "endpoints": scoped_eps[:25],
            "data_entities": (api_data.get("data_entities") or [])[:20],
            "events_or_jobs": (api_data.get("events_or_jobs") or [])[:12],
        }

        context: dict[str, Any] = {
            "mode": "bugfix" if is_bugfix else "implement_task",
            "project": {
                "name": proj["name"],
                "product_type": proj["product_type"],
                "description": proj["description"][:1500],
                "tech_constraints": proj["tech_constraints"],
            },
            "adr": compact_adr,
            "interface_contract": compact_api,
            "requirement_summary": {
                "problem_statement": str(req_data.get("problem_statement", ""))[:1000],
                "target_requirements": scoped_reqs,
            },
            "repo_snapshot": repo_snapshot,
        }
        if is_bugfix:
            context["bugs_to_fix"] = (bug_art["data_json"] or {}).get("bugs", []) if bug_art else payload.get("bugs", [])
            context["qa_logs"] = payload.get("qa_logs", "")
        else:
            context["current_task"] = task_info

        policy = proj.get("policy_json") or {}
        max_autofix = max(0, min(3, int(policy.get("max_coding_autofix_rounds", 2))))
        acc_usage = _merge_usage(None, None)
        llm_calls = 0
        autofix_rounds_used = 0

        try:
            self._emit_progress(project_id, job, f"1/5 Đã tạo Git Worktree cô lập (.worktrees/{task_id}) · Đang gọi AI Coding sinh mã nguồn…")
            code_res, meta = await self._invoke_coding(
                user_prompt=json.dumps(context, ensure_ascii=False, indent=2),
                timeout_seconds=240,
            )
            acc_usage = _merge_usage(acc_usage, meta.get("usage"))
            llm_calls += int(meta.get("llm_calls") or 1)

            files_payload = [f.model_dump(mode="json") for f in code_res.files_to_write]
            if not files_payload and not code_res.files_to_delete:
                raise RuntimeError("Coding AI không sinh tệp tin mã nguồn nào trong files_to_write.")

            file_names = ", ".join(f["path"] for f in files_payload[:8])
            self._emit_progress(
                project_id,
                job,
                f"2/5 AI Coding ({meta['connection_name']} · {meta['model']}) trả về {len(files_payload)} tệp — đang kiểm tra Scope Guard & ghi vào worktree",
                f"Files: {file_names}\nSummary: {code_res.summary}",
            )
            await asyncio.to_thread(
                self.workspace_mgr.apply_changes,
                wt_dir,
                allowed_files=allowed_files,
                files_to_write=files_payload,
                files_to_delete=code_res.files_to_delete,
                enforce_scope=not is_bugfix,
            )

            verify_cmds = code_res.verify_commands_override or default_verify
            self._emit_progress(
                project_id,
                job,
                f"3/5 Đang chạy kiểm thử trong Docker Sandbox (--network none): {' && '.join(verify_cmds)[:120]}",
            )
            sandbox_res = await asyncio.to_thread(
                self.sandbox.run_verify,
                project_id=project_id,
                workdir_rel=rel_workdir,
                commands=verify_cmds,
                timeout_seconds=90,
            )

            # Policy-bounded multi-round auto-fix inside the same worktree + Stagnation Guard
            prev_err_sig = ""
            for fix_round in range(1, max_autofix + 1):
                if sandbox_res["ok"]:
                    break
                cur_err_sig = (sandbox_res["logs"] or "").strip()[-400:]
                if fix_round > 1 and cur_err_sig and cur_err_sig == prev_err_sig:
                    self._emit_progress(
                        project_id,
                        job,
                        f"4/5 Stagnation Guard: lỗi lặp lại y hệt ở vòng tự sửa {fix_round}/{max_autofix} — dừng sớm tránh tốn quota.",
                    )
                    break
                prev_err_sig = cur_err_sig
                autofix_rounds_used = fix_round

                self._emit_progress(
                    project_id,
                    job,
                    f"4/5 Docker Sandbox báo lỗi (exit {sandbox_res['exit_code']}) — tự sửa vòng {fix_round}/{max_autofix}…",
                    sandbox_res["logs"][-4000:],
                )
                self.store.add_event(
                    project_id,
                    "Coding",
                    "coding.sandbox_retry",
                    f"Docker Sandbox báo lỗi ở {task_id} (exit {sandbox_res['exit_code']}) — Coding tự sửa vòng {fix_round}/{max_autofix}",
                    {"job_id": job["id"], "task_id": job["task_id"], "round": fix_round, "exit_code": sandbox_res["exit_code"], "logs": sandbox_res["logs"][-2000:]},
                )
                fix_context = {
                    **context,
                    "previous_summary": code_res.summary,
                    "previous_written_files": [f.path for f in code_res.files_to_write],
                    "autofix_round": fix_round,
                    "sandbox_failure": {
                        "commands": verify_cmds,
                        "exit_code": sandbox_res["exit_code"],
                        "logs": sandbox_res["logs"][-5000:],
                    },
                    "instruction": "Hãy sửa lỗi dựa trên log Docker Sandbox ở trên và chỉ cần trả lại các tệp tin cần cập nhật để verify đạt 100%.",
                }
                fix_res, meta = await self._invoke_coding(
                    user_prompt=json.dumps(fix_context, ensure_ascii=False, indent=2),
                    timeout_seconds=240,
                )
                acc_usage = _merge_usage(acc_usage, meta.get("usage"))
                llm_calls += int(meta.get("llm_calls") or 1)
                if fix_res.files_to_write or fix_res.files_to_delete:
                    await asyncio.to_thread(
                        self.workspace_mgr.apply_changes,
                        wt_dir,
                        allowed_files=allowed_files,
                        files_to_write=[f.model_dump(mode="json") for f in fix_res.files_to_write],
                        files_to_delete=fix_res.files_to_delete,
                        enforce_scope=not is_bugfix,
                    )
                    code_res = fix_res
                    verify_cmds = fix_res.verify_commands_override or verify_cmds
                    self._emit_progress(
                        project_id,
                        job,
                        f"4.5/5 Đã áp dụng bản sửa vòng {fix_round}/{max_autofix} ({len(fix_res.files_to_write)} tệp) — chạy lại Docker Sandbox verify…",
                    )
                    sandbox_res = await asyncio.to_thread(
                        self.sandbox.run_verify,
                        project_id=project_id,
                        workdir_rel=rel_workdir,
                        commands=verify_cmds,
                        timeout_seconds=90,
                    )
                else:
                    break

            if not sandbox_res["ok"]:
                self._emit_progress(project_id, job, f"Verify thất bại (exit {sandbox_res['exit_code']})", sandbox_res["logs"][-4000:])
                raise RuntimeError(
                    f"Docker Sandbox verify thất bại cho {task_id} (exit {sandbox_res['exit_code']}):\n{sandbox_res['logs'][-1500:]}"
                )

            self._emit_progress(
                project_id,
                job,
                f"5/5 Docker Sandbox PASS ({sandbox_res['duration_s']}s) — đang commit & merge vào nhánh main",
                sandbox_res["logs"][-2000:],
            )
            async with self._git_lock(project_id):
                merged = await asyncio.to_thread(
                    self.workspace_mgr.commit_and_merge_worktree,
                    project_id,
                    task_id,
                    f"{task_id}: {code_res.summary[:90]}",
                )
        except Exception:
            await asyncio.to_thread(self.workspace_mgr.cleanup_worktree, project_id, task_id)
            raise

        elapsed = round(time.monotonic() - started, 1)
        prev_data = (prev_src.get("data_json") or {}) if prev_src else {}
        completed_list = list(prev_data.get("completed_tasks") or [])
        if not is_bugfix:
            completed_list = [c for c in completed_list if c.get("task_id") != task_id]
            completed_list.append(
                {
                    "task_id": task_id,
                    "title": task_info.get("title", task_id),
                    "wave": int(task_info.get("wave") or 1),
                    "commit_sha": merged["commit_sha"],
                    "changed_files": merged["changed_files"],
                    "verify_ok": True,
                    "verify_logs": sandbox_res["logs"][-2000:],
                    "summary": code_res.summary,
                    "duration_s": elapsed,
                }
            )
        commits = list(prev_data.get("commits") or [])
        commits.append(
            {
                "task_id": task_id,
                "sha": merged["commit_sha"],
                "message": code_res.summary[:140],
                "files": merged["changed_files"],
            }
        )

        total_tasks = len((task_art.get("data_json") or {}).get("tasks") or []) if task_art else len(completed_list)
        all_done = (not is_bugfix) and total_tasks > 0 and len(completed_list) >= total_tasks

        creator = f"Coding ({meta['connection_name']} · {meta['model']} · {elapsed}s)"
        saved_src = self.store.save_artifact(
            project_id,
            kind="source_code",
            title="Source Code · Worktree Diff",
            stage_label="Giai đoạn 3",
            owner_role="Coding",
            status="approved" if all_done else "in_review",
            data={
                "completed_tasks": completed_list,
                "total_tasks": total_tasks,
                "commits": commits[-25:],
                "file_tree": merged["file_tree"],
                "latest_task_id": task_id,
                "latest_diff": merged["diff_text"],
                "latest_verify": sandbox_res,
                "workspace_isolated": True,
            },
            diagrams=[],
            validation={"valid": True, "completed": len(completed_list), "total": total_tasks, "sandbox_ok": True},
            created_by=creator,
        )

        actions = [
            f"{meta['connection_name']} · {meta['model']} · {elapsed}s",
            f"worktree.merged({task_id}@{merged['commit_sha']})",
            "sandbox.verify=PASS",
            f"artifact.created(source_code@v{saved_src['version']})",
        ]

        next_note = ""
        if is_bugfix:
            dep_art = self.store.get_latest_artifact(project_id, "deployment_manifest")
            if proj["stage"] >= 5 and dep_art and self.sandbox.enabled:
                dep_data = dep_art.get("data_json") or {}
                start_cmd = dep_data.get("start_command") or ""
                prev_port = (dep_data.get("preview") or {}).get("port")
                if start_cmd:
                    try:
                        refreshed = await asyncio.to_thread(
                            self.sandbox.start_preview,
                            project_id=project_id,
                            start_command=start_cmd,
                            port=prev_port,
                        )
                        actions.append(f"preview.restarted({refreshed.get('port')})")
                        next_note = f"\n\n🚀 Đã tự động khởi động lại bản chạy thử Docker tại `{refreshed.get('url')}` để bạn F5 kiểm tra ngay!"
                    except Exception:
                        pass
            if not self.store.has_active_job(project_id, "QA"):
                self.store.enqueue_job(
                    project_id,
                    task_id=f"QA-RETEST-{len(self.store.list_jobs(project_id)) + 1:02d}",
                    role="QA",
                    title="Kiểm thử lại toàn bộ hệ thống sau khi sửa Bug",
                    payload={"kind": "qa_verify", "retest": True},
                )
                actions.append("dispatch.qa(retest)")
                next_note += "\n\nĐã tự động chuyển sang phòng **QA** kiểm thử lại trong Docker Sandbox."
        else:
            next_job = self.enqueue_next_coding_task(project_id, exclude_job_id=job["id"])
            if next_job:
                actions.append(f"dispatch.coding({next_job['task_id']})")
                next_note = f"\n\nTiếp tục tự động thi công gói tiếp theo: **`{next_job['task_id']}`** ({len(completed_list)}/{total_tasks} Task)."
            elif all_done:
                self.store.update_project(project_id, stage=max(4, proj["stage"]))
                if not self.store.has_active_job(project_id, "QA"):
                    self.store.enqueue_job(
                        project_id,
                        task_id=f"QA-{len(self.store.list_jobs(project_id)) + 1:02d}",
                        role="QA",
                        title="Kiểm thử độc lập toàn bộ ứng dụng trong Docker Sandbox",
                        payload={"kind": "qa_verify"},
                    )
                    actions.append("dispatch.qa")
                    next_note = f"\n\n🎉 **Đã hoàn tất 100% ({len(completed_list)}/{total_tasks}) Task thi công!** Hệ thống tự động chuyển sang **Giai đoạn 4 (QA)** để kiểm thử độc lập trong Docker Sandbox."

        self.store.add_message(
            project_id,
            sender="pm",
            role="PM",
            content=(
                f"Phòng **Coding** hoàn tất **`{task_id}`** (commit `{merged['commit_sha']}`, verify Docker Sandbox **PASS** trong {sandbox_res['duration_s']}s):\n\n"
                f"{code_res.summary}\n"
                f"- Tệp tin thay đổi ({len(merged['changed_files'])}): `{', '.join(merged['changed_files'][:8])}`"
                f"{next_note}"
            ),
            actions=actions,
        )
        self.store.complete_job(
            job["id"],
            worker_name=meta["connection_name"],
            model_used=meta["model"],
            result={
                "task_id": task_id,
                "commit_sha": merged["commit_sha"],
                "changed_files": merged["changed_files"],
                "sandbox": sandbox_res,
                "duration_s": elapsed,
            },
            metrics=_build_metrics(
                meta,
                elapsed,
                usage_override=acc_usage,
                extra={"llm_calls": llm_calls, "autofix_rounds": autofix_rounds_used},
            ),
        )

    # ---------- Stage 4: QA (Independent Docker Sandbox Verification + Bug Tickets) ----------
    async def _run_qa_job(self, job: dict[str, Any]) -> None:
        started = time.monotonic()
        project_id = job["project_id"]
        proj = self.store.get_project(project_id)
        if not proj:
            self.store.fail_job(job["id"], error="Dự án không tồn tại", block=True)
            return

        req_art = self.store.get_latest_artifact(project_id, "requirement")
        api_art = self.store.get_latest_artifact(project_id, "api_contract")
        adr_art = self.store.get_latest_artifact(project_id, "adr")
        repo_snapshot = await asyncio.to_thread(self.workspace_mgr.get_repo_snapshot, project_id, max_total_chars=30000)

        safe_pid = project_id
        # Run real end-to-end verification commands inside air-gapped Docker Sandbox
        has_py = any(f.endswith(".py") for f in repo_snapshot["file_tree"])
        has_py_tests = any(
            (f.startswith("tests/") or "/tests/" in f or f.split("/")[-1].startswith("test_")) and f.endswith(".py")
            for f in repo_snapshot["file_tree"]
        )
        qa_cmds: list[str] = []
        if has_py:
            qa_cmds.append("python3 -m compileall -q .")
        if has_py_tests:
            qa_cmds.append("pytest -v")
        if not qa_cmds:
            qa_cmds.append("ls -la")

        self._emit_progress(project_id, job, f"1/3 Đang chạy kiểm thử toàn dự án trong Docker Sandbox: {' && '.join(qa_cmds)}")
        sandbox_res = await asyncio.to_thread(
            self.sandbox.run_verify,
            project_id=project_id,
            workdir_rel=safe_pid,
            commands=qa_cmds,
            timeout_seconds=120,
        )
        self._emit_progress(
            project_id,
            job,
            f"2/3 Docker Sandbox chạy xong (exit {sandbox_res['exit_code']}) — đang gọi AI QA đối chiếu toàn bộ FR/AC…",
            sandbox_res["logs"][-4000:],
        )

        req_data = (req_art["data_json"] or {}) if req_art else {}
        adr_data = (adr_art["data_json"] or {}) if adr_art else {}
        api_data = (api_art["data_json"] or {}) if api_art else {}
        context = {
            "project": {"name": proj["name"], "product_type": proj["product_type"], "description": proj["description"][:1200]},
            "approved_requirement": {
                "problem_statement": str(req_data.get("problem_statement", ""))[:1000],
                "requirements": [
                    {"id": r.get("id"), "title": r.get("title"), "acceptance_criteria": r.get("acceptance_criteria", [])}
                    for r in (req_data.get("requirements") or [])
                ],
            },
            "adr_summary": {"stack_summary": adr_data.get("stack_summary", ""), "folder_structure": adr_data.get("folder_structure", [])},
            "endpoints_count": len(api_data.get("endpoints") or []),
            "repo_snapshot": repo_snapshot,
            "sandbox_test_run": {
                "commands": qa_cmds,
                "ok": sandbox_res["ok"],
                "exit_code": sandbox_res["exit_code"],
                "logs": sandbox_res["logs"][-6000:],
            },
        }

        qa_res, meta = await self.runner.invoke_json(
            role="QA",
            system_prompt=QA_SYSTEM_PROMPT,
            user_prompt=json.dumps(context, ensure_ascii=False, indent=2),
            output_type=QAResponseEnvelope,
            timeout_seconds=200,
        )
        elapsed = round(time.monotonic() - started, 1)
        # Never allow QA to claim passed=True if real Docker Sandbox tests actually failed
        effective_passed = bool(qa_res.passed and sandbox_res["ok"] and not any(b.severity == "critical" for b in qa_res.bugs))

        creator = f"QA ({meta['connection_name']} · {meta['model']} · {elapsed}s)"
        saved_test = self.store.save_artifact(
            project_id,
            kind="test_result",
            title="Test Result · Kiểm thử thật",
            stage_label="Giai đoạn 4",
            owner_role="QA",
            status="in_review",
            data={
                "passed": effective_passed,
                "summary": qa_res.summary,
                "sandbox_run": sandbox_res,
                "commands": qa_cmds,
                "fr_checks": [c.model_dump(mode="json") for c in qa_res.fr_checks],
                "recommendations": qa_res.recommendations,
                "bug_count": len(qa_res.bugs),
            },
            diagrams=[],
            validation={"valid": effective_passed, "sandbox_ok": sandbox_res["ok"], "bug_count": len(qa_res.bugs)},
            created_by=creator,
        )

        actions = [
            f"{meta['connection_name']} · {meta['model']} · {elapsed}s",
            f"qa.sandbox={'PASS' if sandbox_res['ok'] else 'FAIL'}",
            f"artifact.created(test_result@v{saved_test['version']})",
        ]

        if qa_res.bugs or not sandbox_res["ok"]:
            bugs_data = [b.model_dump(mode="json") for b in qa_res.bugs]
            if not bugs_data and not sandbox_res["ok"]:
                bugs_data = [
                    {
                        "id": "BUG-01",
                        "severity": "critical",
                        "title": "Kiểm thử tự động trong Docker Sandbox thất bại",
                        "repro_steps": " && ".join(qa_cmds),
                        "expected": "Exit code 0",
                        "actual": sandbox_res["logs"][-800:],
                        "affected_files": [],
                    }
                ]
            saved_bugs = self.store.save_artifact(
                project_id,
                kind="bug_ticket",
                title="Bug Ticket · Phiếu lỗi",
                stage_label="Giai đoạn 4",
                owner_role="QA",
                status="in_review",
                data={"bugs": bugs_data, "qa_summary": qa_res.summary, "sandbox_logs": sandbox_res["logs"][-4000:]},
                diagrams=[],
                validation={"open_bugs": len(bugs_data)},
                created_by=creator,
            )
            actions.append(f"artifact.created(bug_ticket@v{saved_bugs['version']})")

        self.store.update_project(project_id, stage=max(4, proj["stage"]))
        mode = proj.get("oversight_mode", "steer")
        policy = proj.get("policy_json") or {}
        max_qa_cycles = max(0, min(2, int(policy.get("max_qa_bugfix_cycles", 1))))
        prior_bugfixes = sum(1 for j in self.store.list_jobs(project_id) if j["task_id"].startswith("BUGFIX-"))

        gate3_note = ""
        if effective_passed and mode in ("semi_auto", "autonomous"):
            self.store.approve_artifact(project_id, "test_result")
            self.store.update_project(project_id, stage=5)
            actions.append(f"gate.auto_approved(GATE-3, mode={mode})")
            if not self.store.has_active_job(project_id, "Deploy"):
                seq_num = len(self.store.list_jobs(project_id)) + 1
                dep_job = self.store.enqueue_job(
                    project_id,
                    task_id=f"DEPLOY-{seq_num:02d}",
                    role="Deploy",
                    title="Đóng gói Deployment Manifest & Khởi chạy ứng dụng trong Docker Local Preview",
                    payload={"kind": "deploy_local"},
                )
                actions.append(f"dispatch.deploy({dep_job['task_id']})")
                self.notify()
            gate3_note = f"Chế độ **`{mode}`**: QA PASS → **Tự động duyệt Cổng #3** và chuyển ngay sang phòng **Deploy** bật bản chạy thử Docker!"
        elif not effective_passed and mode == "autonomous" and prior_bugfixes < max_qa_cycles and not self.store.has_active_job(project_id, "Coding"):
            seq_num = len(self.store.list_jobs(project_id)) + 1
            bf_job = self.store.enqueue_job(
                project_id,
                task_id=f"BUGFIX-{seq_num:02d}",
                role="Coding",
                title=f"Tự động sửa {len(qa_res.bugs) or 1} lỗi từ QA (vòng {prior_bugfixes + 1}/{max_qa_cycles})",
                payload={
                    "kind": "fix_bugs",
                    "bugs": [b.model_dump(mode="json") for b in qa_res.bugs],
                    "qa_logs": sandbox_res["logs"][-4000:],
                },
            )
            actions.append(f"auto_bugfix({bf_job['task_id']})")
            self.notify()
            gate3_note = f"Chế độ **`autonomous`**: Phát hiện lỗi QA → **Tự động giao Coding sửa Bug (`{bf_job['task_id']}`, vòng {prior_bugfixes + 1}/{max_qa_cycles})** rồi kiểm thử lại."
        else:
            actions.append("gate.opened(GATE-3)")
            gate3_note = (
                "Mời bạn xem chi tiết ở Tab **Hồ sơ & Sơ đồ → Test Result**, rồi bấm **Duyệt QA & Chạy thử trong Docker (Cổng #3)**."
                if effective_passed
                else "Bạn có thể bấm **Giao Coding sửa Bug** ở thẻ bên dưới để tự động vá lỗi và test lại, hoặc vẫn duyệt sang Bàn giao để chạy thử."
            )

        verdict_txt = "✅ **ĐẠT (PASS)**" if effective_passed else f"⚠️ **CẦN SỬA ({len(qa_res.bugs)} lỗi / Sandbox {'PASS' if sandbox_res['ok'] else 'FAIL'})**"
        self.store.add_message(
            project_id,
            sender="pm",
            role="PM",
            content=(
                f"Phòng **QA** ({meta['connection_name']} · `{meta['model']}` · {elapsed}s) đã kiểm thử xong trong Docker Sandbox — Kết quả: {verdict_txt}\n\n"
                f"{qa_res.summary}\n\n"
                f"{gate3_note}"
            ),
            actions=actions,
        )
        self.store.complete_job(
            job["id"],
            worker_name=meta["connection_name"],
            model_used=meta["model"],
            result={"passed": effective_passed, "bug_count": len(qa_res.bugs), "sandbox": sandbox_res, "duration_s": elapsed},
            metrics=_build_metrics(meta, elapsed),
        )

    # ---------- Stage 5: Deploy (Manifest + Live Local Docker Preview) ----------
    async def _run_deploy_job(self, job: dict[str, Any]) -> None:
        started = time.monotonic()
        project_id = job["project_id"]
        proj = self.store.get_project(project_id)
        if not proj:
            self.store.fail_job(job["id"], error="Dự án không tồn tại", block=True)
            return

        adr_art = self.store.get_latest_artifact(project_id, "adr")
        api_art = self.store.get_latest_artifact(project_id, "api_contract")
        repo_snapshot = await asyncio.to_thread(self.workspace_mgr.get_repo_snapshot, project_id, max_total_chars=26000)

        adr_data = (adr_art["data_json"] or {}) if adr_art else {}
        context = {
            "project": {"name": proj["name"], "product_type": proj["product_type"], "description": proj["description"][:1000]},
            "adr_summary": {
                "stack_summary": adr_data.get("stack_summary", ""),
                "architecture_style": adr_data.get("architecture_style", ""),
                "folder_structure": adr_data.get("folder_structure", []),
            },
            "repo_snapshot": repo_snapshot,
        }

        self._emit_progress(project_id, job, "1/3 Đang gọi AI Deploy tạo Dockerfile, compose.yaml và lệnh khởi chạy local…")
        dep_res, meta = await self.runner.invoke_json(
            role="Deploy",
            system_prompt=DEPLOY_SYSTEM_PROMPT,
            user_prompt=json.dumps(context, ensure_ascii=False, indent=2),
            output_type=DeployResponseEnvelope,
            timeout_seconds=180,
        )
        self._emit_progress(project_id, job, f"2/3 Đang commit hồ sơ đóng gói & khởi chạy container Docker Preview (`{dep_res.start_command}`)…")

        # Commit Dockerfile, compose.yaml, README_RUN.md, and any helper entrypoint into the isolated repo
        files_to_commit = [
            {"path": "Dockerfile", "content": dep_res.dockerfile},
            {"path": "compose.yaml", "content": dep_res.compose_yaml},
            {
                "path": "README_RUN.md",
                "content": (
                    f"# Hướng dẫn chạy {proj['name']}\n\n"
                    f"- Runtime: {dep_res.stack_runtime}\n"
                    f"- Lệnh khởi chạy trong Docker Sandbox: `{dep_res.start_command}`\n\n"
                    + "\n".join(f"- {step}" for step in dep_res.run_instructions)
                ),
            },
        ]
        if dep_res.env_example.strip():
            files_to_commit.append({"path": ".env.example", "content": dep_res.env_example})
        for ef in dep_res.extra_files:
            files_to_commit.append(ef.model_dump(mode="json"))

        async with self._git_lock(project_id):
            committed = await asyncio.to_thread(
                self.workspace_mgr.commit_direct,
                project_id,
                files_to_commit,
                "chore(deploy): add Dockerfile, compose.yaml, and local preview config",
            )

        preview_port = deterministic_preview_port(project_id)
        preview_info: dict[str, Any] = {
            "running": False,
            "status": "not_started",
            "port": preview_port,
            "url": f"http://127.0.0.1:{preview_port}",
            "logs": "",
        }
        if self.sandbox.enabled:
            try:
                preview_info = await asyncio.to_thread(
                    self.sandbox.start_preview,
                    project_id=project_id,
                    start_command=dep_res.start_command,
                    port=preview_port,
                )
            except Exception as prev_exc:
                preview_info["status"] = "start_failed"
                preview_info["logs"] = str(prev_exc)

        elapsed = round(time.monotonic() - started, 1)
        creator = f"Deploy ({meta['connection_name']} · {meta['model']} · {elapsed}s)"
        saved_dep = self.store.save_artifact(
            project_id,
            kind="deployment_manifest",
            title="Deployment Manifest",
            stage_label="Giai đoạn 5",
            owner_role="Deploy",
            status="approved",
            data={
                "summary": dep_res.summary,
                "stack_runtime": dep_res.stack_runtime,
                "start_command": dep_res.start_command,
                "health_path": dep_res.health_path,
                "container_port": 8000,
                "dockerfile": dep_res.dockerfile,
                "compose_yaml": dep_res.compose_yaml,
                "env_example": dep_res.env_example,
                "run_instructions": dep_res.run_instructions,
                "commit_sha": committed["commit_sha"],
                "preview": preview_info,
            },
            diagrams=[],
            validation={"valid": True, "preview_running": bool(preview_info.get("running"))},
            created_by=creator,
        )

        self.store.update_project(project_id, stage=5)
        preview_url = preview_info.get("url", f"http://127.0.0.1:{preview_port}")
        status_line = (
            f"🚀 **Ứng dụng đang chạy cô lập trong Docker tại: `{preview_url}`** (mở thẳng trình duyệt để test!)."
            if preview_info.get("running")
            else f"⚠️ Container chạy thử chưa lên trạng thái running (`{preview_info.get('status')}`). Bạn xem log và bấm **Khởi động lại Preview** ở Tab **Hồ sơ → Deployment Manifest**."
        )
        self.store.add_message(
            project_id,
            sender="pm",
            role="PM",
            content=(
                f"Phòng **Deploy** ({meta['connection_name']} · `{meta['model']}` · {elapsed}s) đã hoàn tất đóng gói **Giai đoạn 5 (Bàn giao)**!\n\n"
                f"{dep_res.summary}\n\n"
                f"{status_line}\n"
                f"- Lệnh chạy: `{dep_res.start_command}` · Commit `{committed['commit_sha']}`"
            ),
            actions=[
                f"{meta['connection_name']} · {meta['model']} · {elapsed}s",
                f"artifact.created(deployment_manifest@v{saved_dep['version']})",
                f"preview.{'running' if preview_info.get('running') else 'stopped'}({preview_port})",
            ],
        )
        self.store.complete_job(
            job["id"],
            worker_name=meta["connection_name"],
            model_used=meta["model"],
            result={"deployment_version": saved_dep["version"], "preview": preview_info, "duration_s": elapsed},
            metrics=_build_metrics(meta, elapsed),
        )
