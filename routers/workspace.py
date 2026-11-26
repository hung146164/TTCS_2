"""Workspace API router: Projects, Evidence, PM Chat, Artifacts, Gates #1/#2, Objections, Jobs, SSE."""
from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import PlainTextResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from core.cli_adapters import list_cli_adapters
from core.db import CoreStore
from core.engine import OrchestrationEngine
from core.runtime_stacks import get_runtime_stack, list_runtime_stacks


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    product_type: str = Field(default="Web / Local App", max_length=80)
    workspace_path: str = Field(default="", max_length=500)
    verify_command: str = Field(default="", max_length=500)
    description: str = Field(min_length=1, max_length=6000)
    oversight_mode: str = Field(default="steer", max_length=24)
    policy_json: dict[str, Any] | None = None


class ProjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    workspace_path: str | None = Field(default=None, max_length=500)
    verify_command: str | None = Field(default=None, max_length=500)
    description: str | None = Field(default=None, max_length=6000)
    oversight_mode: str | None = Field(default=None, max_length=24)
    policy_json: dict[str, Any] | None = None


class EvidenceCreate(BaseModel):
    kind: str = Field(default="Spec / Tài liệu", max_length=80)
    title: str = Field(min_length=1, max_length=240)
    content: str = Field(min_length=1, max_length=40000)


class MessageCreate(BaseModel):
    content: str = Field(min_length=1, max_length=12000)


class ArtifactManualEdit(BaseModel):
    data: dict[str, Any]
    diagrams: list[dict[str, Any]] | None = None


class TechConstraintsInput(BaseModel):
    constraints: str = Field(min_length=1, max_length=2000)


class ObjectionResolveInput(BaseModel):
    option_id: str = Field(min_length=1, max_length=32)
    note: str = Field(default="", max_length=1000)


class PauseInput(BaseModel):
    paused: bool


def _artifact_to_markdown(project_name: str, art: dict[str, Any]) -> str:
    d = art.get("data_json") or {}
    lines = [
        f"# {project_name} — {art['title']} (v{art['version']})",
        f"- **Trạng thái**: {art['status']}",
        f"- **Tạo bởi**: {art['created_by']}",
        "",
    ]
    kind = art["kind"]
    if kind == "requirement":
        if d.get("problem_statement"):
            lines.extend(["## Bài toán", d["problem_statement"], ""])
        if d.get("target_users"):
            lines.extend(["## Đối tượng sử dụng", *[f"- {u}" for u in d["target_users"]], ""])
        if d.get("in_scope"):
            lines.extend(["## Trong phạm vi (In Scope)", *[f"- {x}" for x in d["in_scope"]], ""])
        if d.get("out_of_scope"):
            lines.extend(["## Ngoài phạm vi (Out of Scope)", *[f"- {x}" for x in d["out_of_scope"]], ""])
        lines.append("## Yêu cầu chức năng")
        for r in d.get("requirements") or []:
            lines.append(f"### {r.get('id')} ({r.get('priority', 'P0')}) — {r.get('title')}")
            if r.get("description"):
                lines.append(r["description"])
            for ac in r.get("acceptance_criteria") or []:
                lines.append(f"- {ac}")
            if r.get("evidence_refs"):
                lines.append(f"- *Nguồn*: {', '.join(r['evidence_refs'])}")
            lines.append("")
        if d.get("interfaces"):
            lines.append("## Giao diện / Interfaces")
            for it in d["interfaces"]:
                lines.append(f"- **{it.get('name')}** (`{it.get('kind', '')}`): {it.get('summary', '')}")
            lines.append("")
        if d.get("constraints"):
            lines.extend(["## Ràng buộc & Phi chức năng", *[f"- {c}" for c in d["constraints"]], ""])
        if d.get("edge_cases"):
            lines.extend(["## Tình huống biên (Edge Cases)", *[f"- {c}" for c in d["edge_cases"]], ""])
    elif kind == "adr":
        lines.extend(["## Tóm tắt Stack", d.get("stack_summary", ""), ""])
        if d.get("decisions"):
            lines.append("## Quyết định Kiến trúc")
            for dec in d["decisions"]:
                lines.append(f"### {dec.get('id')} — {dec.get('title')}")
                lines.append(f"- **Quyết định**: {dec.get('decision')}")
                lines.append(f"- **Lý do**: {dec.get('rationale')}")
                if dec.get("tradeoffs"):
                    lines.append(f"- **Đánh đổi**: {dec.get('tradeoffs')}")
                lines.append("")
    elif kind == "task_contract":
        lines.append("## Kế hoạch Task & Wave")
        for t in d.get("tasks") or []:
            lines.append(f"### Wave {t.get('wave', 1)} · {t.get('id')} — {t.get('title')}")
            lines.append(f"- **Mục tiêu**: {t.get('objective')}")
            lines.append(f"- **Allowed files**: `{', '.join(t.get('allowed_files') or [])}`")
            lines.append(f"- **Verify**: `{'; '.join(t.get('verify_commands') or [])}`")
            lines.append("")
    else:
        lines.extend(["```json", json.dumps(d, ensure_ascii=False, indent=2), "```", ""])

    for diag in art.get("diagrams_json") or []:
        lines.extend([
            f"## Sơ đồ: {diag.get('title', diag.get('id', 'Mermaid'))}",
            "```mermaid",
            diag.get("source", ""),
            "```",
            "",
        ])
    return "\n".join(lines)


def create_workspace_router(store: CoreStore, engine: OrchestrationEngine) -> APIRouter:
    router = APIRouter(prefix="/api", tags=["workspace"])

    def require_project(project_id: str) -> dict[str, Any]:
        proj = store.get_project(project_id)
        if not proj:
            raise HTTPException(404, "Không tìm thấy dự án")
        return proj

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

    @router.get("/projects/{project_id}/preview/status")
    def preview_status(project_id: str):
        require_project(project_id)
        dep = store.get_latest_artifact(project_id, "deployment_manifest")
        port = ((dep.get("data_json") or {}).get("preview") or {}).get("port") if dep else None
        return engine.sandbox.get_preview_status(project_id, port=port)

    @router.post("/projects/{project_id}/preview/start")
    def preview_start(project_id: str):
        proj = require_project(project_id)
        dep = store.get_latest_artifact(project_id, "deployment_manifest")
        if not dep:
            raise HTTPException(404, "Chưa có Deployment Manifest để chạy thử")
        data = dep.get("data_json") or {}
        start_cmd = data.get("start_command") or ""
        port = (data.get("preview") or {}).get("port")
        stack_spec = get_runtime_stack((proj.get("policy_json") or {}).get("runtime_stack"))
        try:
            info = engine.sandbox.start_preview(
                project_id=project_id,
                start_command=start_cmd,
                port=port,
                image=stack_spec.sandbox_image,
            )
        except Exception as exc:
            raise HTTPException(500, f"Không thể khởi chạy Docker Preview: {exc}") from exc
        store.add_event(
            project_id,
            "User",
            "preview.started",
            f"Khởi chạy Docker Local Preview tại {info.get('url')}",
            info,
        )
        return info

    @router.get("/projects/{project_id}/artifacts/apk/download")
    def download_android_apk(project_id: str):
        proj = require_project(project_id)
        apk = engine.workspace_mgr.get_apk_info(project_id)
        if not apk.get("available"):
            raise HTTPException(404, "Chưa có file Android APK nào được biên dịch cho dự án này.")
        from pathlib import Path
        apk_path = Path(apk["path"])
        slug = "".join(c if c.isalnum() or c in "-_" else "-" for c in proj["name"].lower()).strip("-") or "app"
        mode_tag = apk.get("build_mode") or ("release" if "release" in apk.get("filename", "") else "debug")
        return Response(
            content=apk_path.read_bytes(),
            media_type="application/vnd.android.package-archive",
            headers={"Content-Disposition": f'attachment; filename="{slug}-{mode_tag}.apk"'},
        )

    @router.post("/projects/{project_id}/flutter/build-apk")
    def rebuild_flutter_apk(project_id: str, async_job: bool = False):
        proj = require_project(project_id)
        if not engine.sandbox.enabled or not hasattr(engine.sandbox, "build_flutter_outputs"):
            raise HTTPException(503, "Docker Sandbox Flutter chưa sẵn sàng.")
        if async_job:
            seq = len(store.list_jobs(project_id)) + 1
            job = store.enqueue_job(
                project_id,
                role="Deploy",
                task_id=f"LOCAL-APK-{seq:02d}",
                title="Đóng gói Android arm64 APK cục bộ (Docker Sandbox)",
                payload={"kind": "local_build_apk"},
                wave=6,
                max_attempts=1,
            )
            engine.notify()
            return {"queued": True, "job": job}
        policy = proj.get("policy_json") or {}
        res = engine.sandbox.build_flutter_outputs(
            project_id=project_id,
            allow_network=(policy.get("network_install") == "allow"),
            timeout_seconds=480,
        )
        apk = engine.workspace_mgr.get_apk_info(project_id)
        store.add_event(
            project_id,
            "User",
            "flutter.apk_built",
            f"Build Flutter Android APK cục bộ: {'PASS' if res.get('ok') else 'FAIL'} ({res.get('duration_s', 0)}s)",
            {"ok": res.get("ok"), "apk": apk},
        )
        return {"build": res, "apk": apk}

    @router.post("/projects/{project_id}/flutter/build-apk-ci")
    def build_flutter_apk_github_ci(project_id: str, build_mode: str = ""):
        require_project(project_id)
        if not engine.github_ci_store:
            raise HTTPException(503, "GitHub CI Builder chưa được khởi tạo.")
        pub = engine.github_ci_store.get_public_config()
        if not pub.get("configured"):
            raise HTTPException(
                422,
                "Chưa cấu hình GitHub PAT! Hãy mở Worker Manager (http://127.0.0.1:8060) → mục GitHub Actions Build Farm để nhập PAT 1 lần duy nhất.",
            )
        eff_mode = "debug" if build_mode == "debug" else ("release" if build_mode == "release" else pub.get("build_mode", "release"))
        seq = len(store.list_jobs(project_id)) + 1
        job = store.enqueue_job(
            project_id,
            role="Deploy",
            task_id=f"CI-APK-{seq:02d}",
            title=f"Build Android {eff_mode.title()} APK trên GitHub CI ({pub['repo']})",
            payload={"kind": "ci_build_apk", "build_mode": eff_mode},
            wave=6,
            max_attempts=1,
        )
        engine.notify()
        return {"queued": True, "job": job, "repo": pub["repo"], "build_mode": eff_mode}

    @router.get("/projects/{project_id}/qa-evidence/{filename}")
    def get_qa_evidence(project_id: str, filename: str):
        require_project(project_id)
        if not re.fullmatch(r"[A-Za-z0-9._-]+\.png", filename):
            raise HTTPException(400, "Tên tệp ảnh bằng chứng QA không hợp lệ")
        ev_dir = (engine.workspace_mgr.project_dir(project_id) / ".qa_evidence").resolve()
        target = (ev_dir / filename).resolve()
        if not str(target).startswith(str(ev_dir)) or not target.exists() or not target.is_file():
            raise HTTPException(404, "Không tìm thấy ảnh bằng chứng QA")
        return Response(content=target.read_bytes(), media_type="image/png")

    @router.post("/projects/{project_id}/preview/stop")
    def preview_stop(project_id: str):
        require_project(project_id)
        info = engine.sandbox.stop_preview(project_id)
        store.add_event(project_id, "User", "preview.stopped", "Đã dừng container Docker Local Preview", info)
        return info

    @router.get("/projects/{project_id}/workspace/files")
    def workspace_files(project_id: str, path: str = ""):
        require_project(project_id)
        if path.strip():
            try:
                content = engine.workspace_mgr.read_file(project_id, path.strip())
            except (FileNotFoundError, ValueError) as exc:
                raise HTTPException(404, str(exc)) from exc
            return {"path": path.strip(), "content": content}
        return {"files": engine.workspace_mgr.list_files(project_id)}

    @router.get("/projects/{project_id}/workspace/download")
    def workspace_download(project_id: str):
        proj = require_project(project_id)
        files = engine.workspace_mgr.list_files(project_id)
        if not files:
            raise HTTPException(404, "Workspace dự án chưa có mã nguồn nào để tải về")
        zip_bytes = engine.workspace_mgr.build_zip_bytes(project_id)
        slug = "".join(c if c.isalnum() or c in "-_" else "-" for c in proj["name"].lower()).strip("-") or "project"
        return Response(
            content=zip_bytes,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{slug}-source.zip"'},
        )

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
    def cancel_job(project_id: str, job_id: str):
        require_project(project_id)
        job = store.cancel_job(project_id, job_id)
        if not job:
            raise HTTPException(409, "Ticket không đang chạy hoặc chờ để hủy")
        return job

    @router.get("/projects/{project_id}/events/stream")
    async def stream_events(project_id: str, request: Request, after_seq: int = 0):
        require_project(project_id)

        async def event_gen():
            cursor = after_seq
            yield f"event: ready\ndata: {json.dumps({'project_id': project_id, 'after_seq': cursor})}\n\n"
            ticks = 0
            while True:
                if await request.is_disconnected():
                    break
                batch = await asyncio.to_thread(store.list_events, project_id, after_seq=cursor, limit=50)
                if batch:
                    ticks = 0
                    for ev in batch:
                        cursor = max(cursor, int(ev["seq"]))
                        yield f"id: {ev['seq']}\nevent: domain_event\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"
                else:
                    ticks += 1
                    if ticks >= 15:
                        ticks = 0
                        yield ": keepalive\n\n"
                await asyncio.sleep(1.0)

        return StreamingResponse(
            event_gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return router
