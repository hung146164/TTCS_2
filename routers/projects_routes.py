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
from core.repo_profiler import format_profile_markdown, import_git_repository, profile_repository
from core.runtime_stacks import get_runtime_stack, list_runtime_stacks, normalize_runtime_stack
from core.skills import list_domain_playbooks, list_stack_skills
from .schemas import (
    ArtifactManualEdit,
    CompanyLessonCreate,
    CompanyLessonPatch,
    EvidenceCreate,
    MessageCreate,
    ProjectCreate,
    ProjectUpdate,
    RepoImportInput,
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
        inferred_policy = dict(body.policy_json or {})
        if not inferred_policy.get("runtime_stack"):
            pt_low = (body.product_type or "").lower()
            if "flutter" in pt_low or "mobile" in pt_low:
                inferred_policy["runtime_stack"] = "flutter-mobile"
            elif "react" in pt_low or "vite" in pt_low or "node" in pt_low:
                inferred_policy["runtime_stack"] = "node-react-vite"
        proj = store.create_project(
            name=body.name,
            product_type=body.product_type,
            workspace_path=ws,
            verify_command=body.verify_command,
            description=body.description,
            oversight_mode=body.oversight_mode,
            policy_json=inferred_policy,
        )
        stack_spec = get_runtime_stack((proj.get("policy_json") or {}).get("runtime_stack"))
        if not (proj.get("tech_constraints") or "").strip():
            store.update_project(proj["id"], tech_constraints=stack_spec.default_tech_constraints)
        store.add_evidence(proj["id"], kind="User Brief", title="Mô tả mục tiêu ban đầu", content=body.description)

        # Optional Brownfield Mode: clone & 0-token profile an existing customer Git repository before PM Intake!
        if (body.import_repo_url or "").strip():
            try:
                ws_dir = engine.workspace_mgr.project_dir(proj["id"])
                imp = import_git_repository(
                    ws_dir,
                    repo_url=body.import_repo_url,
                    branch=body.import_repo_branch,
                )
                prof = profile_repository(ws_dir)
                pol = dict(proj.get("policy_json") or {})
                pol["runtime_stack"] = prof["detected_stack"]
                store.update_project(
                    proj["id"],
                    policy_json=pol,
                    tech_constraints=get_runtime_stack(prof["detected_stack"]).default_tech_constraints,
                    verify_command=body.verify_command or prof["suggested_verify_command"],
                    workspace_path=body.import_repo_url.strip(),
                )
                store.add_evidence(
                    proj["id"],
                    kind="Repo cục bộ",
                    title=f"Hồ sơ Repo có sẵn ({prof['detected_stack']} · {prof['file_count']} tệp)",
                    content=format_profile_markdown(prof, repo_url=imp["repo_url"], head_sha=imp["head_sha"]),
                )
                store.add_event(
                    proj["id"],
                    "System",
                    "repo.imported",
                    f"Brownfield Import: đã clone & phân tích {prof['file_count']} tệp ({prof['detected_stack']}) từ {imp['repo_url']}",
                    {"import": imp, "profile": prof},
                )
            except (ValueError, RuntimeError) as exc:
                store.delete_project(proj["id"])
                raise HTTPException(422, str(exc)) from exc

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
        prev_proj = require_project(project_id)
        raw = body.model_dump(exclude_none=True)
        updates: dict[str, Any] = {}
        for k, v in raw.items():
            updates[k] = v.strip() if isinstance(v, str) else v
        if not updates:
            return prev_proj
        if "policy_json" in updates:
            prev_stack = normalize_runtime_stack((prev_proj.get("policy_json") or {}).get("runtime_stack"))
            new_stack = normalize_runtime_stack((updates["policy_json"] or {}).get("runtime_stack"))
            prev_tc = (prev_proj.get("tech_constraints") or "").strip()
            if new_stack != prev_stack or not prev_tc or "tự đề xuất" in prev_tc.lower():
                updates["tech_constraints"] = get_runtime_stack(new_stack).default_tech_constraints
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
    async def delete_project(project_id: str):
        require_project(project_id)
        for j in store.list_jobs(project_id):
            if j.get("status") in ("pending", "running"):
                try:
                    await engine.cancel_running_job(
                        j["id"],
                        role=str(j.get("role") or ""),
                        execution_id=str(j.get("execution_id") or ""),
                    )
                except Exception:
                    pass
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

    # ---------- Brownfield Repo Import & 0-Token Profiler ----------
    @router.post("/projects/{project_id}/import-repo")
    def import_project_repo(project_id: str, body: RepoImportInput):
        proj = require_project(project_id)
        ws_dir = engine.workspace_mgr.project_dir(project_id)
        try:
            imp = import_git_repository(ws_dir, repo_url=body.repo_url, branch=body.branch)
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(422, str(exc)) from exc
        prof = profile_repository(ws_dir)
        pol = dict(proj.get("policy_json") or {})
        pol["runtime_stack"] = prof["detected_stack"]
        store.update_project(
            project_id,
            policy_json=pol,
            tech_constraints=get_runtime_stack(prof["detected_stack"]).default_tech_constraints,
            verify_command=prof["suggested_verify_command"],
            workspace_path=imp["repo_url"],
        )
        ev = store.add_evidence(
            project_id,
            kind="Repo cục bộ",
            title=f"Hồ sơ Repo có sẵn ({prof['detected_stack']} · {prof['file_count']} tệp)",
            content=format_profile_markdown(prof, repo_url=imp["repo_url"], head_sha=imp["head_sha"]),
        )
        store.add_event(
            project_id,
            "User",
            "repo.imported",
            f"Brownfield Import: đã clone & phân tích {prof['file_count']} tệp ({prof['detected_stack']}) từ {imp['repo_url']}",
            {"import": imp, "profile": prof, "evidence_code": ev["code"]},
        )
        return {"import": imp, "profile": prof, "evidence": ev}

    @router.post("/projects/{project_id}/profile-repo")
    def profile_project_repo(project_id: str):
        proj = require_project(project_id)
        ws_dir = engine.workspace_mgr.project_dir(project_id)
        prof = profile_repository(ws_dir)
        ev = store.add_evidence(
            project_id,
            kind="Repo cục bộ",
            title=f"Cập nhật Hồ sơ Repo ({prof['detected_stack']} · {prof['file_count']} tệp)",
            content=format_profile_markdown(prof, repo_url=proj.get("workspace_path") or ""),
        )
        return {"profile": prof, "evidence": ev}

    # ---------- Executive Outsource Org Overview ----------
    @router.get("/executive/overview")
    def executive_overview():
        all_projects = store.list_projects()
        lessons = store.list_company_lessons()
        active_lessons = [l for l in lessons if l.get("active", True)]
        total_lesson_apps = sum(int(l.get("times_applied") or 0) for l in lessons)

        # Resolve current Multi-AI Org Roster
        role_roster: list[dict[str, Any]] = []
        resolver = getattr(engine.runner, "resolve_role_connection", None)
        for rname in ("PM", "BA", "Architect", "Coding", "QA", "Deploy"):
            conn = resolver(rname) if callable(resolver) else None
            role_roster.append({
                "role": rname,
                "assigned": bool(conn),
                "connection_name": (conn or {}).get("name") or "",
                "provider": (conn or {}).get("provider") or "",
                "cli_tool": (conn or {}).get("cli_tool") or "",
                "model": (conn or {}).get("model") or ("CLI default" if conn else ""),
            })

        # Cross-AI review pairs preview
        cross_pairs: dict[str, dict[str, Any]] = {}
        if hasattr(engine.runner, "resolve_cross_ai_reviewer_role"):
            for author in ("Architect", "Coding"):
                rev_r, rev_info = engine.runner.resolve_cross_ai_reviewer_role(author, ("PM", "QA", "Architect", "Coding"))
                cross_pairs[author] = {"reviewer_role": rev_r, **rev_info}

        grand_tokens = 0
        grand_cache = 0
        grand_wasted = 0
        grand_completed = 0
        grand_failed = 0
        grand_first_pass = 0
        grand_zero_token_gates = 0
        grand_cross_ai_reviews = 0
        grand_pr_critical_caught = 0
        project_cards: list[dict[str, Any]] = []

        for p in all_projects:
            pid = p["id"]
            jobs = store.list_jobs(pid)
            arts = store.list_latest_artifacts(pid)
            evs = store.list_events(pid, limit=250)
            by_kind = {a["kind"]: a for a in arts}

            p_tok = 0
            p_cache = 0
            p_comp = 0
            p_fail = 0
            p_fp = 0
            p_zt = 0
            for j in jobs:
                m = j.get("metrics_json") or {}
                st = j.get("status")
                tok = int(m.get("total_tokens") or 0)
                cr = int(m.get("cache_read_tokens") or 0)
                if st == "completed":
                    p_comp += 1
                    p_tok += tok
                    p_cache += cr
                    if int(j.get("attempt") or 1) <= 1 and int(m.get("autofix_rounds") or 0) == 0:
                        p_fp += 1
                    if tok == 0 and str(j.get("model_used") or m.get("model") or "").startswith("0-token"):
                        p_zt += 1
                elif st in ("failed", "blocked", "cancelled"):
                    p_fail += 1
                    grand_wasted += tok

            p_cross = 0
            p_brownfield = False
            for ev in evs:
                et = str(ev.get("event_type") or "")
                if et in ("architect.tech_review_passed", "architect.tech_review_issues", "coding.pr_review_passed", "coding.pr_review_changes_requested"):
                    p_cross += 1
                if et == "coding.pr_review_changes_requested":
                    grand_pr_critical_caught += int((ev.get("payload_json") or {}).get("critical_count") or 1)
                if et == "repo.imported":
                    p_brownfield = True

            grand_tokens += p_tok
            grand_cache += p_cache
            grand_completed += p_comp
            grand_failed += p_fail
            grand_first_pass += p_fp
            grand_zero_token_gates += p_zt
            grand_cross_ai_reviews += p_cross

            test_data = (by_kind.get("test_result") or {}).get("data_json") or {}
            dep_data = (by_kind.get("deployment_manifest") or {}).get("data_json") or {}
            ws_dir = engine.workspace_mgr.project_dir(pid)
            apk_meta_path = ws_dir / ".artifacts" / "apk_meta.json"
            apk_info = None
            if apk_meta_path.is_file():
                try:
                    import json as _json
                    apk_info = _json.loads(apk_meta_path.read_text(encoding="utf-8", errors="replace"))
                except Exception:
                    apk_info = None

            project_cards.append({
                "id": pid,
                "name": p["name"],
                "product_type": p.get("product_type", ""),
                "runtime_stack": (p.get("policy_json") or {}).get("runtime_stack", "python-fastapi"),
                "mode": "brownfield" if p_brownfield else "greenfield",
                "stage": p.get("stage", 0),
                "status": p.get("status", "active"),
                "completed_jobs": p_comp,
                "failed_jobs": p_fail,
                "first_pass_pct": round((p_fp / p_comp) * 100, 1) if p_comp else 0.0,
                "total_tokens": p_tok,
                "cache_read_tokens": p_cache,
                "zero_token_gates": p_zt,
                "cross_ai_reviews": p_cross,
                "visual_ux_score": test_data.get("visual_ux_score"),
                "preview_url": ((dep_data.get("preview") or {}).get("url")) or "",
                "apk_available": bool(apk_info and apk_info.get("filename")),
                "apk_size_mb": (apk_info or {}).get("size_mb"),
                "handover_url": f"/api/projects/{pid}/handover/download",
            })

        cache_ratio_pct = round((grand_cache / (grand_tokens + grand_cache)) * 100, 1) if (grand_tokens + grand_cache) > 0 else 0.0
        return {
            "summary": {
                "total_projects": len(all_projects),
                "completed_jobs": grand_completed,
                "failed_jobs": grand_failed,
                "first_pass_pct": round((grand_first_pass / grand_completed) * 100, 1) if grand_completed else 0.0,
                "total_tokens": grand_tokens,
                "cache_read_tokens": grand_cache,
                "cache_efficiency_pct": cache_ratio_pct,
                "wasted_tokens": grand_wasted,
                "zero_token_gates": grand_zero_token_gates,
                "cross_ai_reviews": grand_cross_ai_reviews,
                "pr_critical_caught": grand_pr_critical_caught,
                "active_lessons": len(active_lessons),
                "lessons_applied": total_lesson_apps,
            },
            "org_roster": role_roster,
            "cross_ai_pairs": cross_pairs,
            "playbooks": {
                "stack_skills": list_stack_skills(),
                "domain_playbooks": list_domain_playbooks(),
            },
            "projects": project_cards,
        }



