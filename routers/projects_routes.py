"""
Domain: Workspace REST routes for System Capabilities, Projects CRUD, Evidence, PM Chat & Artifacts.
Public: register_project_routes
Depends: core.db, core.engine, core.cli_adapters, core.runtime_stacks, routers.schemas
CalledBy: routers.workspace.create_workspace_router
"""
from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from core.cli_adapters import list_cli_adapters
from core.db import CoreStore
from core.engine import OrchestrationEngine
from core.runtime_stacks import get_runtime_stack, list_runtime_stacks
from .schemas import (
    ArtifactManualEdit,
    EvidenceCreate,
    MessageCreate,
    ProjectCreate,
    ProjectUpdate,
    _artifact_to_markdown,
)


def register_project_routes(
    router: APIRouter,
    store: CoreStore,
    engine: OrchestrationEngine,
    require_project: Callable[[str], dict[str, Any]],
) -> None:
    @router.get("/system/capabilities")
    def system_capabilities():
        return {
            "cli_adapters": list_cli_adapters(),
            "runtime_stacks": list_runtime_stacks(),
        }

    @router.get("/projects")
    def list_projects():
        return store.list_projects()

    @router.post("/projects", status_code=201)
    def create_project(body: ProjectCreate):
        ws = body.workspace_path.strip() or f"./workspaces/{body.name.strip().lower().replace(' ', '-')[:40]}"
        proj = store.create_project(
            name=body.name,
            product_type=body.product_type,
            workspace_path=ws,
            verify_command=body.verify_command,
            description=body.description,
            oversight_mode=body.oversight_mode,
            policy_json=body.policy_json,
        )
        stack_spec = get_runtime_stack((proj.get("policy_json") or {}).get("runtime_stack"))
        if stack_spec.supports_flutter and not (proj.get("tech_constraints") or "").strip():
            store.update_project(proj["id"], tech_constraints=stack_spec.default_tech_constraints)
        store.add_evidence(proj["id"], kind="User Brief", title="Mô tả mục tiêu ban đầu", content=body.description)
        store.add_message(proj["id"], sender="user", role="User", content=body.description)
        store.enqueue_job(
            proj["id"],
            task_id="PM-INTAKE",
            role="PM",
            title="Tiếp nhận dự án & điều phối bước đầu",
            payload={"kind": "user_message", "user_message": body.description},
        )
        engine.notify()
        return get_project_snapshot(proj["id"])

    @router.patch("/projects/{project_id}")
    def update_project(project_id: str, body: ProjectUpdate):
        require_project(project_id)
        raw = body.model_dump(exclude_none=True)
        updates: dict[str, Any] = {}
        for k, v in raw.items():
            updates[k] = v.strip() if isinstance(v, str) else v
        if not updates:
            return require_project(project_id)
        updated = store.update_project(project_id, **updates)
        if "oversight_mode" in updates or "policy_json" in updates:
            store.add_event(
                project_id,
                "User",
                "project.policy_updated",
                f"Cập nhật chế độ tự chủ ({updated['oversight_mode']}) & chính sách vận hành",
                {"oversight_mode": updated["oversight_mode"], "policy_json": updated["policy_json"]},
            )
        return updated

    @router.get("/projects/{project_id}")
    def get_project_snapshot(project_id: str):
        proj = require_project(project_id)
        return {
            "project": proj,
            "evidence": store.list_evidence(project_id),
            "messages": store.list_messages(project_id),
            "artifacts": store.list_latest_artifacts(project_id),
            "objections": store.list_objections(project_id),
            "jobs": store.list_jobs(project_id),
            "events": store.list_events(project_id, limit=150),
            "telemetry": store.get_project_telemetry(project_id),
        }

    @router.delete("/projects/{project_id}")
    def delete_project(project_id: str):
        require_project(project_id)
        try:
            engine.sandbox.stop_preview(project_id)
        except Exception:
            pass
        store.delete_project(project_id)
        return {"ok": True}

    @router.post("/projects/{project_id}/evidence", status_code=201)
    def add_evidence(project_id: str, body: EvidenceCreate):
        require_project(project_id)
        return store.add_evidence(project_id, kind=body.kind, title=body.title, content=body.content)

    @router.post("/projects/{project_id}/messages", status_code=202)
    def post_message(project_id: str, body: MessageCreate):
        require_project(project_id)
        msg = store.add_message(project_id, sender="user", role="User", content=body.content.strip())
        store.add_event(
            project_id,
            "User",
            "user.message_posted",
            body.content.strip()[:120],
            {"message_id": msg["id"]},
        )
        count = len(store.list_jobs(project_id)) + 1
        job = store.enqueue_job(
            project_id,
            task_id=f"PM-TURN-{count:02d}",
            role="PM",
            title="PM xử lý tin nhắn người dùng",
            payload={"kind": "user_message", "user_message": body.content.strip()},
        )
        engine.notify()
        return {"message": msg, "job": job}


    @router.get("/projects/{project_id}/artifacts/{kind}/versions")
    def list_artifact_versions(project_id: str, kind: str):
        require_project(project_id)
        return store.list_artifact_versions(project_id, kind)

    @router.get("/projects/{project_id}/artifacts/{kind}/export")
    def export_artifact_markdown(project_id: str, kind: str):
        proj = require_project(project_id)
        art = store.get_latest_artifact(project_id, kind)
        if not art:
            raise HTTPException(404, f"Chưa có hồ sơ {kind}")
        md = _artifact_to_markdown(proj["name"], art)
        filename = f"{kind}-v{art['version']}.md"
        return PlainTextResponse(
            md,
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @router.put("/projects/{project_id}/artifacts/{kind}")
    def edit_artifact(project_id: str, kind: str, body: ArtifactManualEdit):
        require_project(project_id)
        prev = store.get_latest_artifact(project_id, kind)
        if not prev:
            raise HTTPException(404, f"Chưa có hồ sơ loại {kind}")
        return store.save_artifact(
            project_id,
            kind=kind,
            title=prev["title"],
            stage_label=prev["stage_label"],
            owner_role=prev["owner_role"],
            status="in_review",
            data=body.data,
            diagrams=body.diagrams if body.diagrams is not None else prev["diagrams_json"],
            validation=prev["validation_json"],
            created_by="User (Sửa tay)",
        )

    # ---------- Company Memory (Organizational Lessons Learned) ----------
    class CompanyLessonCreate(BaseModel):
        title: str = Field(..., min_length=4, max_length=240)
        rule: str = Field(..., min_length=8, max_length=2000)
        stack: str = "general"
        category: str = "general"
        severity: str = "high"
        symptom: str = ""
        root_cause: str = ""
        source_project_id: str = ""

    class CompanyLessonPatch(BaseModel):
        title: str | None = None
        rule: str | None = None
        stack: str | None = None
        category: str | None = None
        severity: str | None = None
        symptom: str | None = None
        root_cause: str | None = None
        active: bool | None = None

    @router.get("/company-lessons")
    def list_company_lessons(stack: str = "", active_only: bool = False):
        return store.list_company_lessons(stack=stack or None, active_only=active_only)

    @router.post("/company-lessons", status_code=201)
    def create_company_lesson(body: CompanyLessonCreate):
        try:
            return store.add_company_lesson(
                title=body.title,
                rule=body.rule,
                stack=body.stack,
                category=body.category,
                severity=body.severity,
                symptom=body.symptom,
                root_cause=body.root_cause,
                source_project_id=body.source_project_id,
                source_job_id="manual",
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.patch("/company-lessons/{lesson_id}")
    def patch_company_lesson(lesson_id: str, body: CompanyLessonPatch):
        updated = store.update_company_lesson(lesson_id, **body.model_dump(exclude_none=True))
        if not updated:
            raise HTTPException(404, "Không tìm thấy bài học công ty")
        return updated

    @router.delete("/company-lessons/{lesson_id}")
    def delete_company_lesson(lesson_id: str):
        if not store.delete_company_lesson(lesson_id):
            raise HTTPException(404, "Không tìm thấy bài học công ty")
        return {"deleted": True, "id": lesson_id}


