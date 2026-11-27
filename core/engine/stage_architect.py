"""
Domain: Stage 2 (Software Architect ADR, API/Interface Contract, Wave DAG & Mermaid Gate).
Public: ArchitectStageMixin (_run_architect_job)
Depends: core.contracts, core.engine.prompts, core.engine.helpers, core.runtime_stacks
CalledBy: core.engine.dispatcher.OrchestrationEngine.process_job
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any

from ..contracts import (
    ArchitectResponseEnvelope,
    build_wave_dag_mermaid,
    validate_architect_bundle,
)
from ..diagram_standards import COMPANY_DIAGRAM_STANDARD_ARCHITECT
from ..runtime_stacks import get_runtime_stack
from ..skills import load_stack_skill
from .helpers import _build_metrics, _merge_usage
from .prompts import ARCHITECT_SYSTEM_PROMPT, DiagramRepairBundle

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
        if stack_skill:
            context["stack_engineering_skill"] = stack_skill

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
        arch_payload = job.get("payload_json") or {}
        debate_round = int(arch_payload.get("debate_round") or 0)
        mode = proj.get("oversight_mode", "steer")

        # Internal PM Review & Debate Gate (at least 1 check with Architect, up to 2 revision rounds before handing to Human!)
        pm_review = None
        pm_rev_meta: dict[str, Any] = {}
        if not has_new_blocking_obj and hasattr(self, "_pm_review_stage"):
            self._emit_progress(
                project_id,
                job,
                f"PM đang đọc & kiểm duyệt Hợp đồng Thiết kế v{saved_adr['version']} cùng Architect (vòng {debate_round + 1}/3)…",
            )
            pm_review, pm_rev_meta = await self._pm_review_stage(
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
                },
            )
            if not self.store.verify_job_lease(job["id"], job.get("lease_token")):
                return
            if pm_review and pm_review.verdict == "revise" and debate_round < 1:
                next_round = debate_round + 1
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
                    title=f"Siết lại Thiết kế & Task Contract theo phản biện PM (vòng {next_round}/1)",
                    payload={
                        "kind": "design_architecture",
                        "focus_points": list(arch_payload.get("focus_points") or []) + list(pm_review.issues[:5]),
                        "user_message": arch_payload.get("user_message") or "",
                        "pm_feedback": pm_review.revision_instruction or "; ".join(pm_review.issues),
                        "debate_round": next_round,
                    },
                )
                actions.append(f"pm.review_architect=revise(round={next_round}/2)")
                actions.append(f"dispatch_architect({rev_job['task_id']})")
                issues_md = "\n".join(f"- {it}" for it in pm_review.issues[:6])
                self.store.add_message(
                    project_id,
                    sender="pm",
                    role="PM",
                    content=(
                        f"🔄 **PM kiểm duyệt nội bộ Architect (vòng {next_round}/2)** — chưa mở Cổng #2 vội vì hợp đồng code cần siết chặt thêm:\n\n"
                        f"{pm_review.summary_for_human}\n"
                        + (f"\n{issues_md}\n" if issues_md else "")
                        + f"\n→ Đã yêu cầu phòng **Architect** cập nhật lại thiết kế (`{rev_job['task_id']}`) rồi báo lại cho bạn chốt."
                    ),
                    actions=actions,
                )
                self.notify()
                merged_usage = _merge_usage(meta.get("usage"), pm_rev_meta.get("usage"))
                self.store.complete_job(
                    job["id"],
                    worker_name=meta["connection_name"],
                    model_used=meta["model"],
                    result={"adr_id": saved_adr["id"], "pm_review": pm_review.model_dump(mode="json"), "duration_s": elapsed},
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
            lease_token=job.get("lease_token"),
        )
