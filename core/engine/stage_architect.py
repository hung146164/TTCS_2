"""
Domain: Stage 2 (Software Architect ADR, API/Interface Contract, Wave DAG & Mermaid Gate).
Public: ArchitectStageMixin (_run_architect_job)
Depends: core.contracts, core.engine.prompts, core.engine.helpers, core.runtime_stacks
CalledBy: core.engine.dispatcher.OrchestrationEngine.process_job
"""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
import time
from typing import Any

from ..company_memory import format_lessons_for_prompt, select_relevant_lessons
from ..contracts import (
    ArchitectResponseEnvelope,
    TechReviewEnvelope,
    build_wave_dag_mermaid,
    validate_architect_bundle,
)
from ..diagram_standards import COMPANY_DIAGRAM_STANDARD_ARCHITECT
from ..harness_gates import DEFAULT_PROTECTED_PATHS, find_protected_path_conflicts
from ..runtime_stacks import get_runtime_stack
from ..skills import load_domain_playbook, load_stack_skill
from ..spec_kit import (
    analyze_cross_artifact_consistency,
    render_constitution,
    sync_workspace_constitution,
)
from .helpers import _build_metrics, _merge_usage
from .prompts import ARCHITECT_SYSTEM_PROMPT, PRINCIPAL_TECH_REVIEW_PROMPT, DiagramRepairBundle

logger = logging.getLogger("ai_orchestrator.engine")


class ArchitectStageMixin:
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

        policy = proj.get("policy_json") or {}
        stack_spec = get_runtime_stack(policy.get("runtime_stack"))
        stack_skill = load_stack_skill(stack_spec.id)
        matched_lessons = select_relevant_lessons(
            self.store.list_company_lessons(active_only=True) if hasattr(self.store, "list_company_lessons") else [],
            stack=stack_spec.id,
            product_type=proj.get("product_type", ""),
            query_text=f"{proj.get('name', '')} {proj.get('description', '')} {proj.get('tech_constraints', '')} {json.dumps(req_art['data_json'], ensure_ascii=False)[:1800]}",
            limit=6,
        )
        lessons_block = format_lessons_for_prompt(matched_lessons)
        if matched_lessons and hasattr(self.store, "record_lesson_applications"):
            self.store.record_lesson_applications([str(x["id"]) for x in matched_lessons])

        # 0-token real workspace / starter template file inventory so Architect writes exact `allowed_files`
        # (never guesses `com/example/...` instead of the real template path) and splits Wave 2 cleanly for 3 Devs!
        starter_files: list[str] = []
        try:
            existing_files = await asyncio.to_thread(self.workspace_mgr.list_files, project_id)
            starter_files = list(existing_files[:60])
        except Exception:
            starter_files = []
        if not starter_files:
            if stack_spec.id == "flutter-mobile":
                starter_files = [
                    "pubspec.yaml",
                    "lib/main.dart",
                    "android/app/build.gradle.kts",
                    "android/app/src/main/AndroidManifest.xml",
                    "android/app/src/main/kotlin/com/aiorchestrator/app_template/MainActivity.kt",
                    "web/index.html",
                    "web/manifest.json",
                    "tool/fetch_models.sh",
                    "test/widget_test.dart",
                ]
            elif stack_spec.id == "node-react-vite":
                starter_files = ["package.json", "index.html", "src/main.tsx", "src/App.tsx", "tests/"]
            elif stack_spec.id == "fullstack-py-node":
                starter_files = ["requirements.txt", "app/main.py", "app/static/", "tests/"]
            else:
                starter_files = ["requirements.txt", "app/main.py", "app/templates/", "app/static/", "tests/"]

        prev_adr_digest: dict[str, Any] | None = None
        if prev_adr and isinstance(prev_adr.get("data_json"), dict):
            pad = prev_adr["data_json"]
            prev_tc = self.store.get_latest_artifact(project_id, "task_contract")
            prev_tasks = ((prev_tc or {}).get("data_json") or {}).get("tasks") or []
            prev_adr_digest = {
                "stack_summary": pad.get("stack_summary", ""),
                "architecture_style": pad.get("architecture_style", ""),
                "data_strategy": str(pad.get("data_strategy") or "")[:600],
                "security_rules": list(pad.get("security_rules") or [])[:8],
                "folder_structure": list(pad.get("folder_structure") or [])[:35],
                "decisions": [
                    {"id": d.get("id"), "title": d.get("title"), "decision": str(d.get("decision") or "")[:240]}
                    for d in (pad.get("decisions") or [])[:8]
                    if isinstance(d, dict)
                ],
                "existing_tasks": [
                    {
                        "id": t.get("id"),
                        "wave": t.get("wave"),
                        "title": t.get("title"),
                        "depends_on": t.get("depends_on") or [],
                        "allowed_files": (t.get("allowed_files") or [])[:8],
                    }
                    for t in prev_tasks[:12]
                    if isinstance(t, dict)
                ],
            }

        raw_tc = (proj.get("tech_constraints") or "").strip()
        effective_tc = (
            raw_tc
            if (raw_tc and "tự đề xuất" not in raw_tc.lower())
            else stack_spec.default_tech_constraints
        )
        context = {
            "project": {
                "name": proj["name"],
                "product_type": proj["product_type"],
                "workspace_path": proj["workspace_path"],
                "description": proj["description"],
                "runtime_stack": stack_spec.id,
                "runtime_stack_label": stack_spec.label,
                "sandbox_image": stack_spec.sandbox_image,
                "tech_constraints": effective_tc,
                "locked_stack_policy": (
                    f"BẮT BUỘC TUÂN THỦ 100% STACK ĐÃ CHỌN TỪ ĐẦU DỰ ÁN: `{stack_spec.id}` ({stack_spec.label}). "
                    f"Mặc định chuẩn: {stack_spec.default_tech_constraints}. "
                    "TUYỆT ĐỐI KHÔNG tự đề xuất hay chuyển sang ngôn ngữ/framework khác."
                ),
            },
            "forbidden_protected_paths": list(DEFAULT_PROTECTED_PATHS),
            "existing_workspace_files": starter_files,
            "approved_requirement": req_art["data_json"],
            "evidence": [{"code": e["code"], "title": e["title"], "content": e["content"][:2000]} for e in evidences],
            "resolved_objections": [
                {"code": o["code"], "target_ref": o["target_ref"], "reason": o["reason"], "resolution": o["resolution_json"]}
                for o in resolved_objs
            ],
            "previous_adr_digest": prev_adr_digest,
            "pm_assignment": job["payload_json"],
        }
        if stack_skill:
            context["stack_engineering_skill"] = stack_skill
        dom_id, dom_playbook = load_domain_playbook(
            product_type=proj.get("product_type", ""),
            description=proj.get("description", ""),
            stack_id=stack_spec.id,
        )
        if dom_playbook:
            context["domain_playbook"] = f"[{dom_id}]\n{dom_playbook}"
        if lessons_block:
            context["company_lessons"] = lessons_block
        studio_constitution = render_constitution(
            stack_spec.id,
            product_type=proj.get("product_type", ""),
            hint_text=f"{proj.get('name', '')} {proj.get('description', '')}",
            workspace_dir=proj.get("workspace_path") or None,
            preset=policy.get("spec_kit_preset"),
        )
        context["studio_constitution"] = studio_constitution
        enabled_plugins = list(policy.get("enabled_plugins") or [])
        if enabled_plugins and getattr(self, "plugin_registry", None) is not None:
            plugins_block = self.plugin_registry.format_plugins_prompt_block(enabled_plugins)
            if plugins_block:
                context["enabled_plugins_guide"] = plugins_block
                for pid_slug in enabled_plugins:
                    p_meta = self.plugin_registry.get_plugin(str(pid_slug))
                    if p_meta and p_meta.get("vendor_subdir"):
                        vsub = str(p_meta["vendor_subdir"]).strip("/")
                        if vsub not in starter_files:
                            starter_files.append(f"{vsub}/")

        self._emit_progress(
            project_id,
            job,
            "1/3 Đang đọc Requirement đã duyệt & thiết kế ADR + Interface Contract + Task DAG…",
        )
        envelope, meta = await self.runner.invoke_json(
            role="Architect",
            system_prompt=ARCHITECT_SYSTEM_PROMPT,
            user_prompt=json.dumps(context, ensure_ascii=False, separators=(",", ":")),
            output_type=ArchitectResponseEnvelope,
            timeout_seconds=1800,
        )
        elapsed = round(time.monotonic() - started, 1)

        validation = validate_architect_bundle(envelope, req_art["data_json"], expected_stack=stack_spec.id)

        # Bounded Architect Validator repair (max 1 pass) if protected_paths or locked-stack mismatch is detected
        if not validation["valid"] and (
            validation.get("protected_path_conflicts") or validation.get("stack_mismatch")
        ):
            self.store.add_event(
                project_id,
                "System",
                "architect.validator_repair_requested",
                f"ArchitectValidator phát hiện lỗi hợp đồng/stack — yêu cầu Architect sửa lại (1 lượt): {'; '.join(validation['errors'])[:220]}",
                {
                    "errors": validation["errors"],
                    "protected_path_conflicts": validation.get("protected_path_conflicts") or [],
                    "stack_mismatch": bool(validation.get("stack_mismatch")),
                },
            )
            repair_ctx = dict(context)
            repair_ctx["validator_errors_to_fix"] = validation["errors"]
            repair_ctx["repair_instruction"] = (
                f"1) Loại bỏ hoàn toàn mọi tệp trong {list(DEFAULT_PROTECTED_PATHS)} khỏi `allowed_files`, `folder_structure` và `objective` "
                "(cấu hình pytest đặt trong `pyproject.toml` hoặc cờ CLI). "
                f"2) Bám sát 100% stack đã khóa `{stack_spec.id}` ({stack_spec.label}); không chuyển sang ngôn ngữ/framework khác."
            )
            try:
                fixed_env, _ = await self.runner.invoke_json(
                    role="Architect",
                    system_prompt=ARCHITECT_SYSTEM_PROMPT,
                    user_prompt=json.dumps(repair_ctx, ensure_ascii=False, separators=(",", ":")),
                    output_type=ArchitectResponseEnvelope,
                    timeout_seconds=1200,
                )
                envelope = fixed_env
                validation = validate_architect_bundle(envelope, req_art["data_json"], expected_stack=stack_spec.id)
            except Exception as arch_repair_exc:
                logger.warning("Architect validator repair skipped: %s", arch_repair_exc)

        # 0-token deterministic safety net: scrub any remaining protected_paths from task contracts & folder structure
        if validation.get("protected_path_conflicts"):
            removed_protected: list[str] = []
            default_fallback_scope = (
                ["lib/*", "test/*"]
                if stack_spec.id == "flutter-mobile"
                else (["src/*", "tests/*"] if stack_spec.id == "node-react-vite" else ["app/*", "tests/*"])
            )
            for task in envelope.task_plan.tasks:
                hits = find_protected_path_conflicts(task.allowed_files, DEFAULT_PROTECTED_PATHS)
                if hits:
                    hit_set = set(hits)
                    task.allowed_files = [
                        p
                        for p in task.allowed_files
                        if not find_protected_path_conflicts([p], DEFAULT_PROTECTED_PATHS)
                    ] or list(default_fallback_scope)
                    removed_protected.extend(f"{task.id}:{h}" for h in hits)
                    if "protected_paths" not in (task.objective or ""):
                        task.objective = (
                            (task.objective or "").rstrip()
                            + " (Lưu ý hệ thống: KHÔNG tạo/sửa tệp thuộc protected_paths; dùng pyproject.toml hoặc cờ CLI thay thế.)"
                        )
                    _ = hit_set
            if envelope.adr.folder_structure:
                envelope.adr.folder_structure = [
                    entry
                    for entry in envelope.adr.folder_structure
                    if not find_protected_path_conflicts([entry.split(" ", 1)[0]], DEFAULT_PROTECTED_PATHS)
                ]
            if removed_protected:
                self.store.add_event(
                    project_id,
                    "System",
                    "architect.validator_sanitized",
                    f"Tự gỡ {len(removed_protected)} đường dẫn thuộc protected_paths khỏi hợp đồng Task: {', '.join(removed_protected[:8])}",
                    {"removed": removed_protected},
                )
                validation = validate_architect_bundle(envelope, req_art["data_json"], expected_stack=stack_spec.id)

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
                    timeout_seconds=600,
                )
                if repaired.diagrams:
                    envelope.adr.diagrams = repaired.diagrams
                    validation = validate_architect_bundle(envelope, req_art["data_json"], expected_stack=stack_spec.id)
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

        if not self.store.verify_job_lease(job["id"], job.get("lease_token")):
            return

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

        spec_analysis = analyze_cross_artifact_consistency(
            req_art["data_json"],
            envelope.adr.model_dump(mode="json"),
            envelope.interface_contract.model_dump(mode="json"),
            task_rows,
            stack_id=stack_spec.id,
            product_type=proj.get("product_type", ""),
        )
        saved_analysis = self.store.save_artifact(
            project_id,
            kind="spec_analysis",
            title="Spec-Kit Analysis · Đối chiếu chéo Spec ↔ ADR ↔ Tasks",
            stage_label="Giai đoạn 2",
            owner_role="Architect",
            status="approved" if spec_analysis["status"] != "fail" else "in_review",
            data=spec_analysis,
            diagrams=[],
            validation={
                "valid": spec_analysis["status"] != "fail",
                "status": spec_analysis["status"],
                "score": spec_analysis["score"],
                "critical_count": len(spec_analysis["critical_findings"]),
                "warning_count": len(spec_analysis["warnings"]),
            },
            created_by=f"Spec-Kit Analyze (0-token · {spec_analysis['preset']})",
        )
        self.store.add_event(
            project_id,
            "System",
            "spec_kit.analyze",
            f"Spec-Kit Cross-Artifact Analyze: {spec_analysis['status'].upper()} ({spec_analysis['score']}/100 · {len(spec_analysis['critical_findings'])} lỗi chặn · {len(spec_analysis['warnings'])} cảnh báo)",
            {
                "job_id": job["id"],
                "artifact_id": saved_analysis["id"],
                "status": spec_analysis["status"],
                "score": spec_analysis["score"],
                "critical_findings": spec_analysis["critical_findings"][:5],
                "warnings": spec_analysis["warnings"][:5],
            },
        )

        actions = [
            f"{meta['connection_name']} · {meta['model']} · {elapsed}s",
            f"artifact.created(adr@v{saved_adr['version']})",
            f"artifact.created(api_contract@v{saved_api['version']})",
            f"artifact.created(task_contract@v{saved_tasks['version']})",
            f"spec_kit.analyze={spec_analysis['status']}({spec_analysis['score']}/100)",
        ]

        # Handle optional Architect Objection (max 1 round -> escalate to user; auto-resolve in autonomous mode)
        mode = proj.get("oversight_mode", "steer")
        objection_note = ""
        auto_resolved_arch_obj = False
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
                if mode == "autonomous":
                    opts = obj.get("options_json") or obj.get("options") or []
                    chosen_opt = next((o for o in opts if o.get("recommended")), opts[0] if opts else None)
                    if chosen_opt:
                        opt_id = str(chosen_opt.get("id") or "A")
                        opt_title = str(chosen_opt.get("title") or "")
                        opt_summary = str(chosen_opt.get("summary") or "")
                        self.store.resolve_objection(
                            project_id,
                            obj["id"],
                            option_id=opt_id,
                            note=f"Chế độ autonomous tự động chọn phương án đề xuất: {opt_title}",
                            decided_by="Autonomous",
                        )
                        self.store.add_evidence(
                            project_id,
                            kind="note",
                            title=f"Autonomous · Tự động chốt phản biện Kiến trúc ({obj['code']})",
                            content=(
                                f"Vấn đề ({obj['target_ref']}): {obj['reason']}\n"
                                f"→ Tự động chọn Option {opt_id} ({opt_title}): {opt_summary}"
                            ),
                        )
                        actions.append(f"autonomous.resolve_objection({obj['code']}={opt_id})")
                        objection_note = (
                            f"\n\n🤖 **Chế độ `autonomous` đã tự động chốt phiếu phản biện `{obj['code']}` "
                            f"(`{obj['target_ref']}`)** → **Option {opt_id}: {opt_title}**."
                        )
                    auto_resolved_arch_obj = True
                else:
                    objection_note = f"\n\n⚠️ **Architect có gửi kèm phiếu phản biện `{obj['code']}` (`{obj['target_ref']}`)** — mời bạn chọn Option A/B ở thẻ bên dưới trước khi chốt Cổng #2."

        has_new_blocking_obj = False if auto_resolved_arch_obj else bool(
            envelope.objection
            and envelope.objection.severity == "blocking"
            and not any(o["target_ref"] == envelope.objection.target_ref for o in resolved_objs)
        )
        arch_payload = job.get("payload_json") or {}
        debate_round = int(arch_payload.get("debate_round") or 0)

        # Parallel Independent Reviews on ADR:
        # 1) Principal Tech Reviewer (`Architect:auditor` seat if explicitly assigned, else Cross-AI reviewer)
        # 2) PM Scope & Contract Reviewer (`PM`)
        # Focused Re-check on `debate_round >= 1`: ONLY re-run reviewer(s) that requested revision in v1!
        prior_arch_revisers = list(arch_payload.get("reviewers_requested_revise") or []) if debate_round > 0 else []
        prior_arch_blockers = list(arch_payload.get("prior_blockers_to_verify") or []) if debate_round > 0 else []

        want_tech_review = (
            not has_new_blocking_obj
            and policy.get("cross_ai_tech_review", "allow") != "off"
            and ((not prior_arch_revisers) or ("tech_review" in prior_arch_revisers))
        )
        want_pm_review = (
            not has_new_blocking_obj
            and hasattr(self, "_pm_review_stage")
            and ((not prior_arch_revisers) or ("pm_review" in prior_arch_revisers))
        )

        tech_review: TechReviewEnvelope | None = None
        tech_rev_meta: dict[str, Any] = {}
        tech_rev_routing: dict[str, Any] = {}
        pm_review = None
        pm_rev_meta: dict[str, Any] = {}

        rev_role = "PM"
        rev_seat: str | None = None
        if want_tech_review:
            # Prefer explicitly assigned `Architect:auditor` seat first!
            used_auditor_seat = False
            if hasattr(self.runner, "resolve_seat"):
                aud_conn, aud_meta = self.runner.resolve_seat("Architect", "auditor")
                if aud_conn and not (aud_meta or {}).get("is_fallback"):
                    rev_role = "Architect"
                    rev_seat = "auditor"
                    tech_rev_routing = {
                        "author_role": "Architect",
                        "reviewer_role": "Architect:auditor",
                        "cross_provider": bool((aud_meta or {}).get("distinct_from_base_role")),
                    }
                    used_auditor_seat = True
            if not used_auditor_seat:
                if hasattr(self.runner, "resolve_cross_ai_reviewer_role"):
                    rev_role, tech_rev_routing = self.runner.resolve_cross_ai_reviewer_role(
                        "Architect", ("PM", "QA", "Coding")
                    )
                else:
                    tech_rev_routing = {"author_role": "Architect", "reviewer_role": rev_role, "cross_provider": False}

        if want_tech_review and want_pm_review:
            rev_tag = f"{rev_role}:{rev_seat}" if rev_seat else rev_role
            self._emit_progress(
                project_id,
                job,
                f"⚡ Đang chạy SONG SONG Principal Tech Review ({rev_tag}) & PM Contract Review trên thiết kế v{saved_adr['version']}…",
            )
        elif want_tech_review:
            rev_tag = f"{rev_role}:{rev_seat}" if rev_seat else rev_role
            self._emit_progress(
                project_id,
                job,
                f"Principal Tech Reviewer ({rev_tag}) đang kiểm tra lại kiến trúc v{saved_adr['version']}…",
            )
        elif want_pm_review:
            self._emit_progress(
                project_id,
                job,
                f"PM đang đọc & kiểm duyệt Hợp đồng Thiết kế v{saved_adr['version']} cùng Architect (vòng {debate_round + 1}/2)…",
            )

        async def _execute_tech_review() -> tuple[TechReviewEnvelope | None, dict[str, Any]]:
            if not want_tech_review:
                return None, {}
            tech_ctx: dict[str, Any] = {
                "project": {
                    "name": proj["name"],
                    "product_type": proj["product_type"],
                    "description": str(proj["description"] or "")[:1200],
                    "runtime_stack": stack_spec.id,
                },
                "company_lessons": lessons_block,
                "studio_constitution": studio_constitution,
                "spec_kit_analysis": {
                    "status": spec_analysis["status"],
                    "score": spec_analysis["score"],
                    "critical_findings": spec_analysis["critical_findings"],
                    "warnings": spec_analysis["warnings"][:8],
                },
                "adr": {
                    "stack_summary": envelope.adr.stack_summary,
                    "architecture_style": envelope.adr.architecture_style,
                    "data_strategy": envelope.adr.data_strategy,
                    "security_rules": envelope.adr.security_rules,
                    "decisions": [
                        {"id": d.id, "title": d.title, "decision": d.decision, "rationale": d.rationale[:300]}
                        for d in envelope.adr.decisions[:12]
                    ],
                },
                "tasks": [
                    {
                        "id": t["id"],
                        "title": t["title"],
                        "wave": t["wave"],
                        "allowed_files": t.get("allowed_files", [])[:10],
                        "verify_commands": t.get("verify_commands", [])[:4],
                    }
                    for t in task_rows[:12]
                ],
                "debate_round": debate_round,
            }
            if prior_arch_blockers:
                tech_ctx["prior_blockers_to_verify"] = prior_arch_blockers
            sig_tr = inspect.signature(self.runner.invoke_json)
            tr_kw: dict[str, Any] = {
                "role": rev_role,
                "system_prompt": PRINCIPAL_TECH_REVIEW_PROMPT,
                "user_prompt": json.dumps(tech_ctx, ensure_ascii=False, indent=2),
                "output_type": TechReviewEnvelope,
                "timeout_seconds": 600,
            }
            if rev_seat and "seat" in sig_tr.parameters:
                tr_kw["seat"] = rev_seat
            try:
                res_t, meta_t = await self.runner.invoke_json(**tr_kw)
                if isinstance(res_t, TechReviewEnvelope):
                    return res_t, meta_t
            except Exception as trev_exc:
                logger.info("Cross-AI Principal Tech Review skipped: %s", trev_exc)
            return None, {}

        async def _execute_pm_arch_review() -> tuple[Any, dict[str, Any]]:
            if not want_pm_review:
                return None, {}
            return await self._pm_review_stage(
                project_id=project_id,
                job=job,
                stage_role="Architect",
                debate_round=debate_round,
                artifact_summary={
                    "adr_version": saved_adr["version"],
                    "stack_summary": envelope.adr.stack_summary,
                    "folder_structure": envelope.adr.folder_structure[:25],
                    "fr_coverage_percent": validation["fr_coverage_percent"],
                    "uncovered_frs": validation["uncovered_frs"],
                    "spec_kit_analysis": {
                        "status": spec_analysis["status"],
                        "score": spec_analysis["score"],
                        "critical_findings": spec_analysis["critical_findings"],
                        "warnings": spec_analysis["warnings"][:6],
                    },
                    "endpoint_count": validation["endpoint_count"],
                    "entity_count": validation["entity_count"],
                    "tasks": [
                        {
                            "id": t["id"],
                            "title": t["title"],
                            "wave": t["wave"],
                            "requirement_ids": t.get("requirement_ids", []),
                            "allowed_files": t.get("allowed_files", []),
                            "verify_commands": t.get("verify_commands", []),
                        }
                        for t in task_rows
                    ],
                    **({"prior_blockers_to_verify": prior_arch_blockers} if prior_arch_blockers else {}),
                },
            )

        (tech_review, tech_rev_meta), (pm_review, pm_rev_meta) = await asyncio.gather(
            _execute_tech_review(),
            _execute_pm_arch_review(),
        )
        if not self.store.verify_job_lease(job["id"], job.get("lease_token")):
            return

        is_true_cross_ai = False
        if tech_review is not None:
            def _detect_model_family(model_name: str, provider_name: str = "") -> str:
                m = f"{model_name or ''} {provider_name or ''}".lower()
                if any(k in m for k in ("gpt", "codex", "openai", "o1-", "o3-", "o4-")):
                    return "openai"
                if any(k in m for k in ("claude", "sonnet", "opus", "haiku", "anthropic")):
                    return "anthropic"
                if "gemini" in m or "google" in m:
                    return "google"
                if "deepseek" in m:
                    return "deepseek"
                if "qwen" in m:
                    return "qwen"
                return (provider_name or "").strip().lower()

            author_fam = _detect_model_family(str(meta.get("model") or ""), str(meta.get("provider") or ""))
            rev_fam = _detect_model_family(str(tech_rev_meta.get("model") or ""), str(tech_rev_meta.get("provider") or ""))
            is_true_cross_ai = bool(author_fam and rev_fam and author_fam != rev_fam)
            blockers = [f for f in tech_review.findings if f.severity == "blocker"]
            rev_display_role = f"{rev_role}:{rev_seat}" if rev_seat else rev_role
            rev_label = f"{tech_rev_meta.get('connection_name') or rev_display_role} ({tech_rev_meta.get('model') or 'CLI'})"
            cross_tag = "Cross-AI" if is_true_cross_ai else "Independent Session"
            self.store.add_event(
                project_id,
                "Architect",
                "architect.tech_review_issues" if blockers else "architect.tech_review_passed",
                (
                    f"[{cross_tag} Tech Review · {rev_label}] Phát hiện {len(blockers)} lỗi blocker kiến trúc: {tech_review.summary_for_human[:180]}"
                    if blockers
                    else f"[{cross_tag} Tech Review · {rev_label}] Đạt kiểm định khả thi kỹ thuật ({len(tech_review.findings)} lưu ý): {tech_review.summary_for_human[:180]}"
                ),
                {
                    "job_id": job["id"],
                    "reviewer_role": rev_display_role,
                    "reviewer_connection": tech_rev_meta.get("connection_name", ""),
                    "reviewer_model": tech_rev_meta.get("model", ""),
                    "author_connection": meta.get("connection_name", ""),
                    "author_model": meta.get("model", ""),
                    "cross_provider": is_true_cross_ai,
                    "verdict": tech_review.verdict,
                    "blocker_count": len(blockers),
                    "findings": [f.model_dump(mode="json") for f in tech_review.findings],
                },
            )
            actions.append(
                f"tech_review.{tech_review.verdict}({rev_display_role},cross={is_true_cross_ai},blockers={len(blockers)})"
            )

        tech_blockers = [f for f in (tech_review.findings if tech_review else []) if f.severity == "blocker"]
        arch_revisers: list[str] = []
        if tech_review is not None and tech_review.verdict == "revise" and len(tech_blockers) > 0:
            arch_revisers.append("tech_review")
        if pm_review is not None and pm_review.verdict == "revise":
            arch_revisers.append("pm_review")
        if spec_analysis["status"] == "fail":
            arch_revisers.append("spec_kit_analyze")
        needs_arch_revise = debate_round < 1 and bool(arch_revisers)
        if not has_new_blocking_obj and needs_arch_revise:
            next_round = debate_round + 1
            combined_issues: list[str] = []
            if spec_analysis["critical_findings"]:
                combined_issues.extend(f"[Spec-Kit Analyze] {c}" for c in spec_analysis["critical_findings"][:4])
            if tech_blockers:
                combined_issues.extend(f"[{f.dimension}] {f.title}: {f.detail}" for f in tech_blockers[:4])
            if pm_review and pm_review.issues:
                combined_issues.extend(pm_review.issues[:4])
            feedback_parts: list[str] = []
            if spec_analysis["critical_findings"]:
                feedback_parts.append("Spec-Kit Cross-Artifact Analyze (BẮT BUỘC VÁ): " + "; ".join(spec_analysis["critical_findings"][:4]))
            if tech_review and tech_blockers:
                feedback_parts.append("Phản biện kỹ thuật (Principal Tech Reviewer): " + (tech_review.revision_instructions or "; ".join(f.recommendation or f.detail for f in tech_blockers)))
            if pm_review and pm_review.verdict == "revise":
                feedback_parts.append("Phản biện hợp đồng (PM): " + (pm_review.revision_instruction or "; ".join(pm_review.issues)))

            if pm_review and pm_review.verdict == "revise":
                self.store.add_event(
                    project_id,
                    "PM",
                    "pm.review_architect_revise",
                    f"PM phản biện Architect vòng {next_round}/1: siết chặt {len(pm_review.issues)} điểm trong hợp đồng thiết kế trước khi trình Human.",
                    {"job_id": job["id"], "debate_round": next_round, "issues": pm_review.issues},
                )
            seq_num = len(self.store.list_jobs(project_id)) + 1
            rev_job = self.store.enqueue_job(
                project_id,
                task_id=f"ARCH-REV-{seq_num:02d}",
                role="Architect",
                title=f"Siết lại Thiết kế & Task Contract theo phản biện nội bộ (vòng {next_round}/1)",
                payload={
                    "kind": "design_architecture",
                    "focus_points": list(arch_payload.get("focus_points") or []) + combined_issues[:6],
                    "user_message": arch_payload.get("user_message") or "",
                    "pm_feedback": "\n".join(feedback_parts),
                    "debate_round": next_round,
                    "reviewers_requested_revise": arch_revisers,
                    "prior_blockers_to_verify": combined_issues[:6],
                },
            )
            actions.append(f"pm.review_architect=revise(round={next_round}/1)")
            actions.append(f"dispatch_architect({rev_job['task_id']})")
            issues_md = "\n".join(f"- {it}" for it in combined_issues[:6])
            review_header = (
                f"🔄 **Phản biện nội bộ Architect (vòng {next_round}/1"
                + ((" · Cross-AI Tech Review" if is_true_cross_ai else " · Independent Tech Review") if tech_blockers else "")
                + ")**: chưa mở Cổng #2 vội vì phát hiện điểm cần siết chặt:"
            )
            self.store.add_message(
                project_id,
                sender="pm",
                role="PM",
                content=(
                    f"{review_header}\n\n"
                    + ((tech_review.summary_for_human + "\n") if (tech_review and tech_blockers) else "")
                    + ((pm_review.summary_for_human + "\n") if (pm_review and pm_review.summary_for_human) else "")
                    + (f"\n{issues_md}\n" if issues_md else "")
                    + f"\n→ Đã yêu cầu phòng **Architect** cập nhật lại thiết kế (`{rev_job['task_id']}`) rồi báo lại cho bạn chốt."
                ),
                actions=actions,
            )
            self.notify()
            merged_usage = _merge_usage(_merge_usage(meta.get("usage"), pm_rev_meta.get("usage")), tech_rev_meta.get("usage"))
            self.store.complete_job(
                job["id"],
                worker_name=meta["connection_name"],
                model_used=meta["model"],
                result={
                    "adr_id": saved_adr["id"],
                    "pm_review": pm_review.model_dump(mode="json") if pm_review else None,
                    "tech_review": tech_review.model_dump(mode="json") if tech_review else None,
                    "duration_s": elapsed,
                },
                metrics=_build_metrics(meta, elapsed, usage_override=merged_usage, extra={"pm_review_verdict": "revise", "debate_round": debate_round}),
                lease_token=job.get("lease_token"),
            )
            return

        if pm_review:
            self.store.add_event(
                project_id,
                "PM",
                "pm.review_architect_confirmed",
                f"PM đã đọc & xác nhận bộ Thiết kế v{saved_adr['version']} sau {debate_round} vòng phản biện — trình Human chốt.",
                {"job_id": job["id"], "debate_round": debate_round},
            )
            actions.append(f"pm.review_architect=approved(rounds={debate_round})")

        spec_ok_for_auto = (spec_analysis["status"] != "fail") or (
            debate_round >= 1 and int(validation.get("task_count") or 0) > 0
        )
        auto_gate2 = mode == "autonomous" and not has_new_blocking_obj and spec_ok_for_auto

        if auto_gate2:
            for k in ("adr", "api_contract", "task_contract"):
                self.store.approve_artifact(project_id, k, auto_mode="autonomous")
            self.store.update_project(project_id, stage=3)
            repo_dir = self.workspace_mgr.ensure_repo(project_id, proj["name"])
            try:
                sync_workspace_constitution(
                    repo_dir,
                    stack_id=stack_spec.id,
                    product_type=proj.get("product_type", ""),
                    project_name=proj.get("name", ""),
                    preset=policy.get("spec_kit_preset"),
                )
            except Exception:
                pass
            actions.append("gate.auto_approved(GATE-2, mode=autonomous)")
            first_code_job = self.enqueue_next_coding_task(project_id)
            if first_code_job:
                actions.append(f"dispatch.coding({first_code_job['task_id']})")
            spec_warn = (
                " *(cảnh báo: Spec-Kit vẫn còn lỗi sau vòng phản biện — đã tự đi tiếp vì còn Task khả thi)*"
                if spec_analysis["status"] == "fail"
                else ""
            )
            gate_line = (
                f"Chế độ **`autonomous`**: Thiết kế đạt chuẩn → **Tự động chốt Cổng #2**, khởi tạo Git Workspace và giao gói đầu tiên **`{first_code_job['task_id']}`** cho phòng **Coding**.{spec_warn}"
                if first_code_job
                else f"Chế độ **`autonomous`**: Đã tự động chốt Cổng #2 sang Giai đoạn 3.{spec_warn}"
            )
        else:
            actions.append("gate.opened(GATE-2)")
            gate_line = "Mời bạn xem sơ đồ kiến trúc, ERD & Wave DAG ở Tab **Hồ sơ & Sơ đồ**, rồi bấm **Chốt Thiết kế & Bắt đầu Code (Cổng #2)**."

        tech_line = None
        if tech_review is not None:
            tr_tag = "Cross-AI Tech Review" if is_true_cross_ai else "Independent Tech Review"
            tr_who = tech_rev_meta.get("connection_name") or tech_rev_routing.get("reviewer_role") or "Reviewer"
            tech_line = f"🛡️ **{tr_tag} ({tr_who}):** {tech_review.summary_for_human}"

        summary_lines = [
            f"Phòng **Architect** ({meta['connection_name']} · `{meta['model']}` · {elapsed}s) đã hoàn tất trọn bộ thiết kế **Giai đoạn 2**:",
            "",
            envelope.summary.strip(),
            "",
            f"- **Stack**: {envelope.adr.stack_summary}",
            f"- **Hồ sơ đã tạo**: ADR v{saved_adr['version']} ({len(envelope.adr.decisions)} quyết định, {len(adr_diagrams)} sơ đồ) · Interface Contract v{saved_api['version']} ({validation['endpoint_count']} endpoints, {validation['entity_count']} bảng dữ liệu) · Task Plan v{saved_tasks['version']} (**{validation['task_count']} Task / {validation['wave_count']} Wave**).",
            f"- **Độ phủ Requirement**: **{validation['fr_coverage_percent']}% FR**" + (f" *(cảnh báo: {', '.join(validation['uncovered_frs'])})*" if validation["uncovered_frs"] else " (đầy đủ 100%)."),
            f"- **Spec-Kit Cross-Artifact Analyze**: **{spec_analysis['status'].upper()} ({spec_analysis['score']}/100)** · {len(spec_analysis['critical_findings'])} lỗi chặn · {len(spec_analysis['warnings'])} cảnh báo.",
            (f"\n{tech_line}" if tech_line else None),
            (f"\n✅ **PM đã kiểm duyệt hợp đồng cùng Architect ({debate_round} vòng chỉnh sửa):** {pm_review.summary_for_human}" if (pm_review and pm_review.summary_for_human) else None),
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
        final_usage = _merge_usage(_merge_usage(meta.get("usage"), pm_rev_meta.get("usage")), tech_rev_meta.get("usage"))
        self.store.complete_job(
            job["id"],
            worker_name=meta["connection_name"],
            model_used=meta["model"],
            result={
                "adr_version": saved_adr["version"],
                "api_version": saved_api["version"],
                "task_version": saved_tasks["version"],
                "validation": validation,
                "spec_analysis": {
                    "status": spec_analysis["status"],
                    "score": spec_analysis["score"],
                    "critical_findings": spec_analysis["critical_findings"],
                    "warnings": spec_analysis["warnings"],
                },
                "tech_review": tech_review.model_dump(mode="json") if tech_review else None,
                "duration_s": elapsed,
            },
            metrics=_build_metrics(meta, elapsed, usage_override=final_usage),
            lease_token=job.get("lease_token"),
        )
