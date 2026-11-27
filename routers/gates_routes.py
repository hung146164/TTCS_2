"""
Domain: Workspace REST routes for Stage Gates (#1/#2/#3), Role Dispatch, Objections & Job Controls.
Public: register_gate_routes
Depends: core.db, core.engine, routers.schemas
CalledBy: routers.workspace.create_workspace_router
"""
from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, HTTPException

from core.db import CoreStore
from core.engine import OrchestrationEngine
from .schemas import ObjectionResolveInput, PauseInput, TechConstraintsInput


def register_gate_routes(
    router: APIRouter,
    store: CoreStore,
    engine: OrchestrationEngine,
    require_project: Callable[[str], dict[str, Any]],
) -> None:
    @router.post("/projects/{project_id}/dispatch-ba", status_code=202)
    def manual_dispatch_ba(project_id: str):
        proj = require_project(project_id)
        if store.has_active_job(project_id, "BA"):
            raise HTTPException(409, "Phòng BA đang xử lý một ticket khác cho dự án này")
        prev = store.get_latest_artifact(project_id, "requirement")
        ver = (prev["version"] + 1) if prev else 1
        seq_num = len(store.list_jobs(project_id)) + 1
        store.update_project(project_id, stage=max(1, proj["stage"]))
        job = store.enqueue_job(
            project_id,
            task_id=f"BA-REQ-{seq_num:02d}",
            role="BA",
            title=f"Lập đặc tả Requirement v{ver} & Sơ đồ nghiệp vụ",
            payload={"kind": "generate_requirement", "scope_brief": proj["description"], "focus_points": []},
        )
        engine.notify()
        return job

    @router.post("/projects/{project_id}/dispatch-architect", status_code=202)
    def manual_dispatch_architect(project_id: str):
        proj = require_project(project_id)
        req = store.get_latest_artifact(project_id, "requirement")
        if not req or req["status"] != "approved":
            raise HTTPException(409, "Cần duyệt Requirement (Cổng #1) trước khi khởi chạy Architect")
        if store.has_active_job(project_id, "Architect"):
            raise HTTPException(409, "Phòng Architect đang xử lý một ticket cho dự án này")
        prev = store.get_latest_artifact(project_id, "adr")
        ver = (prev["version"] + 1) if prev else 1
        seq_num = len(store.list_jobs(project_id)) + 1
        store.update_project(project_id, stage=max(2, proj["stage"]))
        job = store.enqueue_job(
            project_id,
            task_id=f"ARCH-{seq_num:02d}",
            role="Architect",
            title=f"Thiết kế ADR + Interface Contract + Task DAG v{ver}",
            payload={"kind": "design_architecture", "focus_points": []},
        )
        engine.notify()
        return job


    @router.post("/projects/{project_id}/artifacts/{kind}/approve")
    def approve_artifact(project_id: str, kind: str):
        proj = require_project(project_id)
        approved = store.approve_artifact(project_id, kind)
        if not approved:
            raise HTTPException(404, f"Chưa có hồ sơ loại {kind} để duyệt")
        if kind == "requirement":
            store.update_project(project_id, stage=max(2, proj["stage"]))
            store.add_event(
                project_id,
                "User",
                "gate.approved",
                f"Người dùng duyệt Cổng #1 · Requirement v{approved['version']}",
                {"gate": "GATE-1", "version": approved["version"]},
            )
            store.add_message(
                project_id,
                sender="pm",
                role="PM",
                content=(
                    f"Đã khóa **Requirement v{approved['version']} (Approved)** làm nguồn sự thật gốc.\n\n"
                    "Bước tiếp theo trước khi giao **Architect**: hãy chọn nhanh định hướng kỹ thuật bên dưới "
                    "hoặc bấm **Để Architect tự đề xuất**."
                ),
                actions=[f"gate.approved(GATE-1, v{approved['version']})", "ask_tech_constraints()"],
            )
        return approved

    @router.post("/projects/{project_id}/gates/2/approve")
    def approve_gate_2(project_id: str):
        proj = require_project(project_id)
        open_blocking = [
            o for o in store.list_objections(project_id)
            if o["status"] != "resolved" and o["severity"] == "blocking"
        ]
        if open_blocking:
            raise HTTPException(409, f"Còn phiếu phản biện chưa chốt ({open_blocking[0]['code']}); hãy chốt trước khi bắt đầu Code.")
        approved_kinds = []
        for kind in ("adr", "api_contract", "task_contract"):
            res = store.approve_artifact(project_id, kind)
            if res:
                approved_kinds.append(kind)
        if "task_contract" not in approved_kinds:
            raise HTTPException(409, "Chưa có Task Contract từ Architect để chốt Cổng #2")
        store.update_project(project_id, stage=3)
        engine.workspace_mgr.ensure_repo(project_id, proj["name"])
        store.add_event(
            project_id,
            "User",
            "gate.approved",
            "Người dùng chốt Thiết kế (Cổng #2) → Khởi tạo Git Workspace cô lập & bắt đầu Coding",
            {"gate": "GATE-2", "approved": approved_kinds},
        )
        task_art = store.get_latest_artifact(project_id, "task_contract")
        tasks = (task_art["data_json"].get("tasks") or []) if task_art else []
        first_job = engine.enqueue_next_coding_task(project_id)
        next_line = (
            f"Hệ thống đã khởi tạo **Git Workspace cô lập trong Docker** và tự động giao gói đầu tiên **`{first_job['task_id']}`** cho phòng **Coding**."
            if first_job
            else "Dự án đã chuyển sang **Giai đoạn 3 (Thi công)** — bấm **Chạy Coding** để bắt đầu."
        )
        store.add_message(
            project_id,
            sender="pm",
            role="PM",
            content=(
                f"Đã khóa trọn bộ hồ sơ thiết kế (**ADR + Interface Contract + {len(tasks)} Task Contracts**).\n\n"
                f"{next_line}"
            ),
            actions=["gate.approved(GATE-2)", f"tasks.locked({len(tasks)})"]
            + ([f"dispatch.coding({first_job['task_id']})"] if first_job else []),
        )
        return {"ok": True, "approved": approved_kinds, "task_count": len(tasks), "first_job": first_job}

    @router.post("/projects/{project_id}/dispatch-coding", status_code=202)
    def manual_dispatch_coding(project_id: str):
        proj = require_project(project_id)
        task_art = store.get_latest_artifact(project_id, "task_contract")
        if not task_art or task_art["status"] != "approved":
            raise HTTPException(409, "Cần chốt Thiết kế (Cổng #2) trước khi chạy Coding")
        if store.has_active_job(project_id, "Coding"):
            raise HTTPException(409, "Phòng Coding đang thi công một gói Task cho dự án này")
        store.update_project(project_id, stage=max(3, proj["stage"]))
        job = engine.enqueue_next_coding_task(project_id)
        if not job:
            raise HTTPException(409, "Tất cả Task trong Task Contract đã hoàn tất hoặc chưa sẵn sàng phụ thuộc")
        return job

    @router.post("/projects/{project_id}/dispatch-qa", status_code=202)
    def manual_dispatch_qa(project_id: str):
        proj = require_project(project_id)
        if store.has_active_job(project_id, "QA"):
            raise HTTPException(409, "Phòng QA đang kiểm thử cho dự án này")
        seq_num = len(store.list_jobs(project_id)) + 1
        store.update_project(project_id, stage=max(4, proj["stage"]))
        job = store.enqueue_job(
            project_id,
            task_id=f"QA-{seq_num:02d}",
            role="QA",
            title="Kiểm thử độc lập toàn bộ ứng dụng trong Docker Sandbox",
            payload={"kind": "qa_verify"},
        )
        engine.notify()
        return job

    @router.post("/projects/{project_id}/dispatch-bugfix", status_code=202)
    def manual_dispatch_bugfix(project_id: str):
        require_project(project_id)
        if store.has_active_job(project_id, "Coding"):
            raise HTTPException(409, "Phòng Coding đang xử lý một ticket khác cho dự án này")
        bug_art = store.get_latest_artifact(project_id, "bug_ticket")
        if not bug_art:
            raise HTTPException(404, "Chưa có phiếu lỗi Bug Ticket nào từ QA")
        seq_num = len(store.list_jobs(project_id)) + 1
        bugs = (bug_art.get("data_json") or {}).get("bugs") or []
        job = store.enqueue_job(
            project_id,
            task_id=f"BUGFIX-{seq_num:02d}",
            role="Coding",
            title=f"Sửa {len(bugs)} lỗi từ QA (Bug Ticket v{bug_art['version']})",
            payload={
                "kind": "fix_bugs",
                "bugs": bugs,
                "qa_logs": (bug_art.get("data_json") or {}).get("sandbox_logs", ""),
            },
        )
        engine.notify()
        return job

    @router.post("/projects/{project_id}/gates/3/approve")
    def approve_gate_3(project_id: str):
        require_project(project_id)
        test_art = store.approve_artifact(project_id, "test_result")
        if not test_art:
            raise HTTPException(409, "Chưa có kết quả kiểm thử Test Result từ QA để duyệt Cổng #3")
        store.update_project(project_id, stage=5)
        store.add_event(
            project_id,
            "User",
            "gate.approved",
            f"Người dùng duyệt Cổng #3 (QA v{test_art['version']}) → Chuyển sang Giai đoạn 5 (Bàn giao & Docker Preview)",
            {"gate": "GATE-3", "version": test_art["version"]},
        )
        dep_job = None
        if not store.has_active_job(project_id, "Deploy"):
            seq_num = len(store.list_jobs(project_id)) + 1
            dep_job = store.enqueue_job(
                project_id,
                task_id=f"DEPLOY-{seq_num:02d}",
                role="Deploy",
                title="Đóng gói Deployment Manifest & Khởi chạy ứng dụng trong Docker Local Preview",
                payload={"kind": "deploy_local"},
            )
            engine.notify()
        store.add_message(
            project_id,
            sender="pm",
            role="PM",
            content=(
                f"Đã duyệt **QA Test Result v{test_art['version']} (Cổng #3)**!\n\n"
                "Phòng **Deploy** đang đóng gói `Dockerfile`, `compose.yaml` và khởi chạy bản chạy thử cô lập trong Docker để bạn mở trình duyệt kiểm tra trực tiếp."
            ),
            actions=["gate.approved(GATE-3)"] + ([f"dispatch.deploy({dep_job['task_id']})"] if dep_job else []),
        )
        return {"ok": True, "test_version": test_art["version"], "deploy_job": dep_job}

    @router.post("/projects/{project_id}/dispatch-deploy", status_code=202)
    def manual_dispatch_deploy(project_id: str):
        proj = require_project(project_id)
        if store.has_active_job(project_id, "Deploy"):
            raise HTTPException(409, "Phòng Deploy đang xử lý một ticket cho dự án này")
        seq_num = len(store.list_jobs(project_id)) + 1
        store.update_project(project_id, stage=max(5, proj["stage"]))
        job = store.enqueue_job(
            project_id,
            task_id=f"DEPLOY-{seq_num:02d}",
            role="Deploy",
            title="Đóng gói Deployment Manifest & Khởi chạy ứng dụng trong Docker Local Preview",
            payload={"kind": "deploy_local"},
        )
        engine.notify()
        return job


    @router.post("/projects/{project_id}/tech-constraints")
    def save_tech_constraints(project_id: str, body: TechConstraintsInput):
        proj = require_project(project_id)
        updated = store.update_project(project_id, tech_constraints=body.constraints.strip(), stage=max(2, proj["stage"]))
        store.add_event(
            project_id,
            "User",
            "tech_constraints.saved",
            f"Chốt định hướng kỹ thuật: {body.constraints.strip()[:120]}",
            {"constraints": body.constraints.strip()},
        )
        store.add_message(
            project_id,
            sender="user",
            role="User",
            content=f"Định hướng kỹ thuật: {body.constraints.strip()}",
        )
        store.add_message(
            project_id,
            sender="pm",
            role="PM",
            content=(
                f"Đã ghi nhận định hướng kỹ thuật: **{body.constraints.strip()}**.\n\n"
                "Mọi điều kiện đầu vào đã đủ. Bạn có thể bấm **Khởi chạy Architect** ngay bên dưới để phòng Kiến trúc thiết kế hệ thống & chia Task Wave."
            ),
            actions=["tech_constraints.locked()", "ready_for_architect()"],
        )
        return updated

    @router.post("/projects/{project_id}/objections/{objection_id}/resolve")
    def resolve_objection(project_id: str, objection_id: str, body: ObjectionResolveInput):
        require_project(project_id)
        resolved = store.resolve_objection(project_id, objection_id, option_id=body.option_id, note=body.note)
        if not resolved:
            raise HTTPException(404, "Không tìm thấy phiếu phản biện")
        store.add_message(
            project_id,
            sender="user",
            role="User",
            content=f"Chốt phiếu phản biện {resolved['code']}: chọn Option {body.option_id}" + (f" ({body.note})" if body.note else ""),
        )
        return resolved

    @router.post("/projects/{project_id}/jobs/pause")
    def set_queue_paused(project_id: str, body: PauseInput):
        require_project(project_id)
        updated = store.update_project(project_id, paused=body.paused)
        store.add_event(
            project_id,
            "User",
            "queue.paused" if body.paused else "queue.resumed",
            "Tạm dừng hàng đợi execution_jobs" if body.paused else "Mở lại hàng đợi execution_jobs",
            {"paused": body.paused},
        )
        if not body.paused:
            engine.notify()
        return updated

    @router.post("/projects/{project_id}/jobs/{job_id}/retry")
    def retry_job(project_id: str, job_id: str):
        require_project(project_id)
        job = store.retry_job(project_id, job_id)
        if not job:
            raise HTTPException(409, "Ticket không ở trạng thái lỗi/chặn để chạy lại")
        engine.notify()
        return job

    @router.post("/projects/{project_id}/jobs/{job_id}/cancel")
    async def cancel_job(project_id: str, job_id: str):
        require_project(project_id)
        job = store.cancel_job(project_id, job_id)
        if not job:
            raise HTTPException(409, "Ticket không đang chạy hoặc chờ để hủy")
        await engine.cancel_running_job(
            job_id,
            role=str(job.get("role") or ""),
            execution_id=str(job.get("execution_id") or ""),
        )
        return job

