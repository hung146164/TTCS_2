"""
Domain: Workspace REST routes for Stage Gates (#1/#2/#3), Role Dispatch, Objections & Job Controls.
Public: register_gate_routes
Depends: core.db, core.engine, routers.schemas
CalledBy: routers.workspace.create_workspace_router
"""
from __future__ import annotations

import asyncio
from typing import Any, Callable

from fastapi import APIRouter, HTTPException

from core.db import CoreStore
from core.engine import OrchestrationEngine
from core.engine.helpers import _is_quota_error
from core.runtime_stacks import get_runtime_stack
from core.spec_kit import sync_workspace_constitution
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
    def approve_artifact(project_id: str, kind: str, auto_dispatch: bool = False):
        proj = require_project(project_id)
        if kind == "requirement" and store.has_active_job(project_id, "BA"):
            raise HTTPException(
                409,
                "Phòng BA đang chỉnh sửa theo vòng phản biện; hãy đợi xong rồi duyệt Cổng #1.",
            )
        approved = store.approve_artifact(project_id, kind)
        if not approved:
            raise HTTPException(404, f"Chưa có hồ sơ loại {kind} để duyệt")
        if kind == "requirement":
            stack_spec = get_runtime_stack((proj.get("policy_json") or {}).get("runtime_stack"))
            cur_tc = (proj.get("tech_constraints") or "").strip()
            if not cur_tc or "tự đề xuất" in cur_tc.lower():
                cur_tc = stack_spec.default_tech_constraints
                store.update_project(project_id, stage=max(2, proj["stage"]), tech_constraints=cur_tc)
            else:
                store.update_project(project_id, stage=max(2, proj["stage"]))
            store.add_event(
                project_id,
                "User",
                "gate.approved",
                f"Người dùng duyệt Cổng #1 · Requirement v{approved['version']}",
                {"gate": "GATE-1", "version": approved["version"], "runtime_stack": stack_spec.id},
            )
            arch_job = None
            if auto_dispatch and not store.has_active_job(project_id, "Architect"):
                prev_adr = store.get_latest_artifact(project_id, "adr")
                ver = (prev_adr["version"] + 1) if prev_adr else 1
                seq_num = len(store.list_jobs(project_id)) + 1
                arch_job = store.enqueue_job(
                    project_id,
                    task_id=f"ARCH-{seq_num:02d}",
                    role="Architect",
                    title=f"Thiết kế ADR + Interface Contract + Task DAG v{ver}",
                    payload={"kind": "design_architecture", "focus_points": []},
                )
                engine.notify()
            next_msg = (
                f"Đã tự động giao **`{arch_job['task_id']}`** cho phòng **Architect** thiết kế đúng theo stack này."
                if arch_job
                else "Bấm **Khởi chạy Giai đoạn 2 (Architect)** ngay bên dưới để phòng Kiến trúc thiết kế đúng theo stack này."
            )
            store.add_message(
                project_id,
                sender="pm",
                role="PM",
                content=(
                    f"Đã khóa **Requirement v{approved['version']} (Approved)** làm nguồn sự thật gốc.\n\n"
                    f"Stack đã khóa từ đầu dự án: **`{stack_spec.id}` — {stack_spec.label}**\n"
                    f"Định hướng kỹ thuật: **{cur_tc}**\n\n"
                    f"{next_msg}"
                ),
                actions=[
                    f"gate.approved(GATE-1, v{approved['version']})",
                    f"stack.locked({stack_spec.id})",
                ]
                + ([f"dispatch.architect({arch_job['task_id']})"] if arch_job else ["ready_for_architect()"]),
            )
        return approved

    @router.post("/projects/{project_id}/gates/2/approve")
    def approve_gate_2(project_id: str):
        proj = require_project(project_id)
        if store.has_active_job(project_id, "Architect"):
            raise HTTPException(
                409,
                "Phòng Architect đang hoàn tất vòng phản biện thiết kế; hãy đợi xong rồi chốt Cổng #2.",
            )
        req_art = store.get_latest_artifact(project_id, "requirement")
        req_approved = bool(req_art and req_art.get("status") == "approved")
        open_blocking = [
            o for o in store.list_objections(project_id)
            if o["status"] != "resolved"
            and o["severity"] == "blocking"
            and not (
                req_approved
                and (
                    str(o.get("target_artifact") or "").lower() == "requirement"
                    or str(o.get("raised_by") or "").upper() == "BA"
                )
            )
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
        repo_dir = engine.workspace_mgr.ensure_repo(project_id, proj["name"])
        try:
            policy = proj.get("policy_json") or {}
            stack_spec = get_runtime_stack(policy.get("runtime_stack"))
            sync_workspace_constitution(
                repo_dir,
                stack_id=stack_spec.id,
                product_type=proj.get("product_type", ""),
                project_name=proj.get("name", ""),
                preset=policy.get("spec_kit_preset"),
            )
        except Exception:
            pass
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
        store.update_project(project_id, stage=max(3, proj["stage"]))
        jobs = engine.enqueue_ready_coding_tasks(project_id)
        if not jobs:
            raise HTTPException(409, "Tất cả Task đã hoàn tất, đang chạy hết ghế Coder rảnh, hoặc chưa thỏa phụ thuộc Wave.")
        return jobs[0]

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
            payload={"kind": "qa_verify", "force": True},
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
        bugs = (bug_art.get("data_json") or {}).get("bugs") or []
        jobs = engine.enqueue_owner_routed_bugfixes(
            project_id,
            bugs=bugs,
            qa_logs=(bug_art.get("data_json") or {}).get("sandbox_logs", ""),
            task_prefix="BUGFIX",
            title_prefix=f"Sửa lỗi từ QA (Bug Ticket v{bug_art['version']})",
        )
        return jobs[0] if len(jobs) == 1 else {"jobs": jobs, "parallel": True}

    @router.post("/projects/{project_id}/gates/3/approve")
    async def approve_gate_3(project_id: str, force: bool = False):
        require_project(project_id)
        if store.has_active_job(project_id, "QA"):
            raise HTTPException(
                409,
                "Phòng QA đang chạy kiểm thử lại; hãy đợi xong trước khi duyệt Cổng #3.",
            )
        active_bugfixes = [
            j
            for j in store.list_jobs(project_id)
            if j.get("role") == "Coding"
            and j.get("status") in ("pending", "running")
            and str(j.get("task_id") or "").startswith("BUGFIX-")
        ]
        if active_bugfixes and not force:
            raise HTTPException(
                409,
                "Đang có ticket BUGFIX chạy song song — hãy đợi xong hoặc dùng Duyệt cưỡng bức để tự hủy BUGFIX và đóng gói.",
            )
        cancelled_bf: list[str] = []
        if active_bugfixes and force:
            for bfj in active_bugfixes:
                try:
                    store.cancel_job(project_id, bfj["id"])
                    cancelled_bf.append(str(bfj.get("task_id") or bfj["id"]))
                    await engine.cancel_running_job(
                        bfj["id"],
                        role="Coding",
                        execution_id=str(bfj.get("execution_id") or ""),
                    )
                except Exception:
                    pass
        test_art = store.approve_artifact(project_id, "test_result")
        if not test_art:
            raise HTTPException(409, "Chưa có kết quả kiểm thử Test Result từ QA để duyệt Cổng #3")
        latest_bug = store.get_latest_artifact(project_id, "bug_ticket")
        if latest_bug and latest_bug.get("status") != "approved":
            try:
                store.approve_artifact(project_id, "bug_ticket")
            except Exception:
                pass
        store.update_project(project_id, stage=5)
        store.add_event(
            project_id,
            "User",
            "gate.approved",
            f"Người dùng duyệt Cổng #3 (QA v{test_art['version']}) → Chuyển sang Giai đoạn 5 (Bàn giao & Docker Preview)"
            + (f" · Đã hủy {len(cancelled_bf)} BUGFIX đang chạy" if cancelled_bf else ""),
            {"gate": "GATE-3", "version": test_art["version"], "force": force, "cancelled_bugfixes": cancelled_bf},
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
        cancel_note = (
            f"\n*(Đã tự hủy ticket sửa lỗi đang chạy: {', '.join(f'`{t}`' for t in cancelled_bf)}.)*"
            if cancelled_bf
            else ""
        )
        store.add_message(
            project_id,
            sender="pm",
            role="PM",
            content=(
                f"Đã duyệt **QA Test Result v{test_art['version']} (Cổng #3)**!{cancel_note}\n\n"
                "Phòng **Deploy** đang đóng gói `Dockerfile`, `compose.yaml` và khởi chạy bản chạy thử cô lập trong Docker để bạn mở trình duyệt kiểm tra trực tiếp."
            ),
            actions=["gate.approved(GATE-3)"]
            + ([f"dispatch.deploy({dep_job['task_id']})"] if dep_job else []),
        )
        return {
            "ok": True,
            "test_version": test_art["version"],
            "deploy_job": dep_job,
            "cancelled_bugfixes": cancelled_bf,
        }

    @router.post("/projects/{project_id}/jobs/retry-quota-blocked")
    def retry_quota_blocked_jobs(project_id: str):
        require_project(project_id)
        retried_ids: list[str] = []
        for j in store.list_jobs(project_id):
            if j.get("status") != "blocked":
                continue
            metrics = j.get("metrics_json") or {}
            err_txt = str(j.get("last_error") or "")
            if metrics.get("block_reason") == "quota" or _is_quota_error(err_txt):
                res = store.retry_job(project_id, j["id"])
                if res:
                    retried_ids.append(str(j.get("task_id") or j["id"]))
        if retried_ids:
            engine.notify()
            store.add_event(
                project_id,
                "User",
                "jobs.quota_bulk_retried",
                f"Chạy tiếp {len(retried_ids)} ticket bị chặn do Quota: {', '.join(retried_ids[:8])}",
                {"task_ids": retried_ids},
            )
        return {"ok": True, "retried": len(retried_ids), "task_ids": retried_ids}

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
        constraints_val = body.constraints.strip()
        if "tự đề xuất" in constraints_val.lower():
            stack_spec = get_runtime_stack((proj.get("policy_json") or {}).get("runtime_stack"))
            constraints_val = stack_spec.default_tech_constraints
        updated = store.update_project(project_id, tech_constraints=constraints_val, stage=max(2, proj["stage"]))
        store.add_event(
            project_id,
            "User",
            "tech_constraints.saved",
            f"Chốt định hướng kỹ thuật: {constraints_val[:120]}",
            {"constraints": constraints_val},
        )
        store.add_message(
            project_id,
            sender="user",
            role="User",
            content=f"Định hướng kỹ thuật: {constraints_val}",
        )
        store.add_message(
            project_id,
            sender="pm",
            role="PM",
            content=(
                f"Đã ghi nhận định hướng kỹ thuật: **{constraints_val}**.\n\n"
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
        jobs = store.list_jobs(project_id)
        target = next((j for j in jobs if j.get("id") == job_id), None)
        if target and any(
            j.get("id") != job_id
            and j.get("task_id") == target.get("task_id")
            and j.get("status") in ("pending", "running", "completed")
            for j in jobs
        ):
            raise HTTPException(
                409,
                f"Ticket {target['task_id']} đã có luồng khác đang chạy hoặc đã hoàn thành — không cần thử lại trùng.",
            )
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

