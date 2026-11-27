"""
Domain: Stages 0-1 (PM conversation orchestrator & BA Requirement specification).
Public: PMBAStageMixin (_run_pm_job, _run_ba_job)
Depends: core.contracts, core.engine.prompts, core.engine.helpers, core.runtime_stacks
CalledBy: core.engine.dispatcher.OrchestrationEngine.process_job
"""
from __future__ import annotations

import asyncio
import inspect
import json
import time
from typing import Any

from ..contracts import (
    BAResponseEnvelope,
    PMReviewEnvelope,
    PMTurnResult,
    validate_requirement_artifact,
)
from ..llm_runner import RoleLLMRunner
from ..qa_triage import compute_input_hash
from ..runtime_stacks import get_runtime_stack
from .helpers import _build_metrics, _merge_usage
from .prompts import (
    BA_SYSTEM_PROMPT,
    DiagramRepairBundle,
    PM_REVIEW_ARCHITECT_PROMPT,
    PM_REVIEW_BA_PROMPT,
    PM_SYSTEM_PROMPT,
)

MAX_PM_DEBATE_ROUNDS = 2


class PMBAStageMixin:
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

        desc_text = str(proj.get("description") or "").strip()
        user_turns = sum(1 for m in history if m.get("sender") == "user")
        brief_clarity_hint = (
            "Đề bài ban đầu còn rất ngắn và chưa có Evidence hay câu trả lời làm rõ từ người dùng. "
            "Nếu đây là game, app giọng nói/cảm biến, hoặc nghiệp vụ còn thiếu luật thắng-thua/điều khiển/nội dung: "
            "BẮT BUỘC hỏi 2-4 câu ngắn kèm gợi ý mặc định hợp lý (`intent='clarify'`) thay vì tự bịa luật kỳ dị!"
            if (proj["stage"] == 0 and not req_art and not evidences and len(desc_text) < 180 and user_turns <= 1)
            else ""
        )

        context = {
            "project": {
                "name": proj["name"],
                "product_type": proj["product_type"],
                "workspace_path": proj["workspace_path"],
                "description": proj["description"],
                "stage": proj["stage"],
                "tech_constraints": proj["tech_constraints"],
            },
            "brief_clarity_hint": brief_clarity_hint,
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

        policy_cur = dict(proj.get("policy_json") or {})
        pm_sess = policy_cur.get("pm_session") if isinstance(policy_cur.get("pm_session"), dict) else {}
        pm_sid = str(pm_sess.get("session_id") or "").strip()
        pm_wid = str(pm_sess.get("worker_id") or "").strip()
        sig_pm = inspect.signature(self.runner.invoke_json)
        use_pm_resume = False
        if "session_id" in sig_pm.parameters and pm_sid:
            cur_pm_wid = ""
            if hasattr(self.runner, "resolve_seat"):
                pm_conn, _ = self.runner.resolve_seat("PM")
                cur_pm_wid = str((pm_conn or {}).get("worker_id") or (pm_conn or {}).get("endpoint") or "")
            if not pm_wid or not cur_pm_wid or cur_pm_wid == pm_wid:
                use_pm_resume = True

        # Delta Context when resuming PM's live CLI session (~50-70% smaller prompt, preserves KV-Cache!)
        if use_pm_resume:
            last_pm_idx = -1
            for idx, m in enumerate(history):
                if m.get("sender") == "pm":
                    last_pm_idx = idx
            new_msgs = history[last_pm_idx + 1 :] if last_pm_idx >= 0 else history[-3:]
            pm_payload_ctx: dict[str, Any] = {
                "mode": "delta_resume",
                "project_status": {
                    "name": proj["name"],
                    "stage": proj["stage"],
                    "tech_constraints": proj["tech_constraints"],
                },
                "latest_artifacts_delta": {
                    "requirement": {"version": req_art["version"], "status": req_art["status"]} if req_art else None,
                    "adr": {"version": adr_art["version"], "status": adr_art["status"]} if adr_art else None,
                    "source_code": {
                        "version": src_art["version"],
                        "completed": len((src_art["data_json"] or {}).get("completed_tasks") or []),
                        "total": (src_art["data_json"] or {}).get("total_tasks", 0),
                    } if src_art else None,
                    "test_result": {
                        "version": test_art["version"],
                        "passed": (test_art["data_json"] or {}).get("passed"),
                        "bug_count": (test_art["data_json"] or {}).get("bug_count", 0),
                    } if test_art else None,
                    "deployment_preview": ((dep_art["data_json"] or {}).get("preview") or {}).get("url") if dep_art else None,
                },
                "open_objections": context["open_objections"],
                "new_messages": [{"sender": m["sender"], "role": m["role"], "content": m["content"][:1500]} for m in new_msgs[-4:]],
                "trigger": job["payload_json"],
            }
        else:
            pm_payload_ctx = context

        pm_invoke_kw: dict[str, Any] = {
            "role": "PM",
            "system_prompt": PM_SYSTEM_PROMPT,
            "user_prompt": json.dumps(pm_payload_ctx, ensure_ascii=False, indent=2),
            "output_type": PMTurnResult,
        }
        if use_pm_resume:
            pm_invoke_kw["session_id"] = pm_sid

        pm_result, meta = await self.runner.invoke_json(**pm_invoke_kw)
        # Fencing check: if user cancelled this PM ticket while LLM was generating, do NOT post ghost reply or dispatch!
        if not self.store.verify_job_lease(job["id"], job.get("lease_token")):
            return
        elapsed = round(time.monotonic() - started, 1)

        new_pm_sid = str(meta.get("session_id") or "").strip()
        new_pm_wid = str(meta.get("worker_id") or "").strip()
        if new_pm_sid and (new_pm_sid != pm_sid or new_pm_wid != pm_wid):
            policy_cur["pm_session"] = {"session_id": new_pm_sid, "worker_id": new_pm_wid}
            self.store.update_project(project_id, policy_json=policy_cur)

        actions = [f"{meta['connection_name']} · {meta['model']} · {elapsed}s", f"pm.intent={pm_result.intent}"]
        if meta.get("resumed"):
            actions.append("pm.session_resumed")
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
                            "user_instruction": instr,
                            "bugs": [{"id": f"REQ-{seq_num:02d}", "severity": "high", "title": instr[:160], "repro_steps": instr}],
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
            lease_token=job.get("lease_token"),
        )

    async def _pm_review_stage(
        self,
        *,
        project_id: str,
        job: dict[str, Any],
        stage_role: str,
        debate_round: int,
        artifact_summary: dict[str, Any],
    ) -> tuple[PMReviewEnvelope | None, dict[str, Any]]:
        """
        Internal PM confirmation & debate gate (runs at least once on BA & Architect outputs, up to MAX_PM_DEBATE_ROUNDS=2).
        Reuses PM's persistent CLI session (`pm_session`) so PM keeps full Human conversation context at minimal token cost.
        """
        can_pm_review = type(self.runner) is RoleLLMRunner or bool(getattr(self.runner, "supports_pm_review", False))
        if not can_pm_review:
            return None, {}
        proj = self.store.get_project(project_id)
        if not proj:
            return None, {}
        policy_cur = dict(proj.get("policy_json") or {})
        pm_sess = policy_cur.get("pm_session") if isinstance(policy_cur.get("pm_session"), dict) else {}
        pm_sid = str(pm_sess.get("session_id") or "").strip()
        pm_wid = str(pm_sess.get("worker_id") or "").strip()
        sig_pm = inspect.signature(self.runner.invoke_json)
        use_pm_resume = False
        if "session_id" in sig_pm.parameters and pm_sid:
            cur_pm_wid = ""
            if hasattr(self.runner, "resolve_seat"):
                pm_conn, _ = self.runner.resolve_seat("PM")
                cur_pm_wid = str((pm_conn or {}).get("worker_id") or (pm_conn or {}).get("endpoint") or "")
            if not pm_wid or not cur_pm_wid or cur_pm_wid == pm_wid:
                use_pm_resume = True

        can_revise = debate_round < MAX_PM_DEBATE_ROUNDS
        review_ctx: dict[str, Any] = {
            "review_target": stage_role,
            "debate_round": debate_round,
            "max_debate_rounds": MAX_PM_DEBATE_ROUNDS,
            "can_revise": can_revise,
            "project": {
                "name": proj["name"],
                "product_type": proj["product_type"],
                "description": proj["description"][:1500],
                "tech_constraints": proj["tech_constraints"],
            },
            "artifact_to_review": artifact_summary,
        }
        if not use_pm_resume:
            recent_user = [
                {"sender": m["sender"], "content": m["content"][:900]}
                for m in self.store.list_messages(project_id)[-8:]
                if m.get("sender") == "user"
            ]
            review_ctx["recent_user_messages"] = recent_user

        invoke_kw: dict[str, Any] = {
            "role": "PM",
            "system_prompt": PM_REVIEW_BA_PROMPT if stage_role == "BA" else PM_REVIEW_ARCHITECT_PROMPT,
            "user_prompt": json.dumps(review_ctx, ensure_ascii=False, indent=2),
            "output_type": PMReviewEnvelope,
            "timeout_seconds": 150,
        }
        if use_pm_resume:
            invoke_kw["session_id"] = pm_sid

        try:
            review_res, r_meta = await self.runner.invoke_json(**invoke_kw)
        except Exception as exc:
            self.store.add_event(
                project_id,
                "PM",
                "pm.review_skipped",
                f"PM bỏ qua kiểm duyệt {stage_role} do lỗi tạm thời ({str(exc)[:140]}) — chuyển thẳng Human xem.",
                {"job_id": job["id"], "stage_role": stage_role},
            )
            return None, {}

        new_sid = str(r_meta.get("session_id") or "").strip()
        new_wid = str(r_meta.get("worker_id") or "").strip()
        if new_sid and (new_sid != pm_sid or new_wid != pm_wid):
            policy_cur["pm_session"] = {"session_id": new_sid, "worker_id": new_wid}
            self.store.update_project(project_id, policy_json=policy_cur)
        # Hard-enforce max 2 debate rounds even if LLM says revise at round >= 2
        if not can_revise and review_res.verdict == "revise":
            review_res = PMReviewEnvelope(
                verdict="approve",
                summary_for_human=(
                    f"Đã hoàn tất tối đa {MAX_PM_DEBATE_ROUNDS} vòng phản biện nội bộ PM ↔ {stage_role}. "
                    + review_res.summary_for_human
                )[:1600],
                issues=review_res.issues,
                revision_instruction="",
            )
        return review_res, r_meta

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
        ba_payload = job.get("payload_json") or {}
        debate_round = int(ba_payload.get("debate_round") or 0)
        pm_feedback = str(ba_payload.get("pm_feedback") or "").strip()
        ba_input_hash = compute_input_hash(
            proj["description"],
            [(e["code"], e["title"], e["content"][:500]) for e in evidences],
            ba_payload.get("scope_brief") or "",
            ba_payload.get("focus_points") or [],
            ba_payload.get("user_message") or "",
            pm_feedback,
        )
        if (
            prev_req
            and not ba_payload.get("force")
            and prev_req.get("status") != "rejected"
            and (prev_req.get("data_json") or {}).get("input_hash") == ba_input_hash
        ):
            elapsed_hit = round(time.monotonic() - started, 1)
            self.store.add_event(
                project_id,
                "BA",
                "ba.hash_cache_hit",
                f"0-Token BA Hash Cache HIT: đề bài & Evidence không đổi — giữ nguyên Requirement v{prev_req['version']}.",
                {"job_id": job["id"], "input_hash": ba_input_hash},
            )
            self.store.complete_job(
                job["id"],
                worker_name="Hash Cache (0-token)",
                model_used="0-token-cache",
                result={"artifact_id": prev_req["id"], "version": prev_req["version"], "cached": True, "duration_s": elapsed_hit},
                metrics=_build_metrics({"usage": {}, "llm_calls": 0}, elapsed_hit, extra={"cache_hit": True}),
                lease_token=job.get("lease_token"),
            )
            return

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

        if not self.store.verify_job_lease(job["id"], job.get("lease_token")):
            return

        req_data = envelope.requirement.model_dump(mode="json")
        req_data["input_hash"] = ba_input_hash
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

        # Internal PM Review & Debate Gate (at least 1 check with BA, up to MAX_PM_DEBATE_ROUNDS=2 before handing to Human!)
        pm_review: PMReviewEnvelope | None = None
        pm_rev_meta: dict[str, Any] = {}
        if not blocking_q and not has_blocking_obj:
            self._emit_progress(
                project_id,
                job,
                f"PM đang đọc & kiểm duyệt Requirement v{saved['version']} cùng BA (vòng {debate_round + 1}/{MAX_PM_DEBATE_ROUNDS + 1})…",
            )
            pm_review, pm_rev_meta = await self._pm_review_stage(
                project_id=project_id,
                job=job,
                stage_role="BA",
                debate_round=debate_round,
                artifact_summary={
                    "version": saved["version"],
                    "summary": envelope.summary,
                    "problem_statement": req_data.get("problem_statement", ""),
                    "requirements": [
                        {
                            "id": r.get("id"),
                            "title": r.get("title"),
                            "acceptance_criteria": r.get("acceptance_criteria", []),
                        }
                        for r in (req_data.get("requirements") or [])
                    ],
                },
            )
            if not self.store.verify_job_lease(job["id"], job.get("lease_token")):
                return
            if pm_review and pm_review.verdict == "revise" and debate_round < MAX_PM_DEBATE_ROUNDS:
                next_round = debate_round + 1
                self.store.add_event(
                    project_id,
                    "PM",
                    "pm.review_ba_revise",
                    f"PM phản biện BA vòng {next_round}/{MAX_PM_DEBATE_ROUNDS}: phát hiện {len(pm_review.issues)} điểm cần sửa trước khi trình Human.",
                    {"job_id": job["id"], "debate_round": next_round, "issues": pm_review.issues},
                )
                seq_num = len(self.store.list_jobs(project_id)) + 1
                rev_job = self.store.enqueue_job(
                    project_id,
                    task_id=f"BA-REV-{seq_num:02d}",
                    role="BA",
                    title=f"Chỉnh sửa Requirement theo phản biện PM (vòng {next_round}/{MAX_PM_DEBATE_ROUNDS})",
                    payload={
                        "kind": "generate_requirement",
                        "scope_brief": ba_payload.get("scope_brief") or proj["description"],
                        "focus_points": list(ba_payload.get("focus_points") or []) + list(pm_review.issues[:5]),
                        "user_message": ba_payload.get("user_message") or "",
                        "pm_feedback": pm_review.revision_instruction or "; ".join(pm_review.issues),
                        "debate_round": next_round,
                        "force": True,
                    },
                )
                actions.append(f"pm.review_ba=revise(round={next_round}/{MAX_PM_DEBATE_ROUNDS})")
                actions.append(f"dispatch_ba({rev_job['task_id']})")
                issues_md = "\n".join(f"- {it}" for it in pm_review.issues[:6])
                self.store.add_message(
                    project_id,
                    sender="pm",
                    role="PM",
                    content=(
                        f"🔄 **PM kiểm duyệt nội bộ BA (vòng {next_round}/{MAX_PM_DEBATE_ROUNDS})** — chưa trình bạn duyệt vội vì phát hiện điểm cần siết lại:\n\n"
                        f"{pm_review.summary_for_human}\n"
                        + (f"\n{issues_md}\n" if issues_md else "")
                        + f"\n→ Đã yêu cầu phòng **BA** chỉnh sửa (`{rev_job['task_id']}`) rồi báo lại cho bạn chốt."
                    ),
                    actions=actions,
                )
                self.notify()
                merged_usage = _merge_usage(meta.get("usage"), pm_rev_meta.get("usage"))
                self.store.complete_job(
                    job["id"],
                    worker_name=meta["connection_name"],
                    model_used=meta["model"],
                    result={"artifact_id": saved["id"], "version": saved["version"], "pm_review": pm_review.model_dump(mode="json"), "duration_s": elapsed},
                    metrics=_build_metrics(meta, elapsed, usage_override=merged_usage, extra={"pm_review_verdict": "revise", "debate_round": debate_round}),
                    lease_token=job.get("lease_token"),
                )
                return
            if pm_review:
                self.store.add_event(
                    project_id,
                    "PM",
                    "pm.review_ba_confirmed",
                    f"PM đã đọc & xác nhận Requirement v{saved['version']} sau {debate_round} vòng phản biện — trình Human chốt.",
                    {"job_id": job["id"], "debate_round": debate_round},
                )
                actions.append(f"pm.review_ba=approved(rounds={debate_round})")

        auto_gate1 = mode in ("semi_auto", "autonomous") and not blocking_q and not has_blocking_obj

        summary_lines = [
            f"Phòng **BA** ({meta['connection_name']} · `{meta['model']}` · {elapsed}s) đã hoàn tất **Requirement v{saved['version']}**.",
            "",
            envelope.summary.strip(),
            "",
            f"- Yêu cầu chức năng: **{validation['fr_count']} FR** · Tiêu chí nghiệm thu: **{validation['ac_count']} AC** · Sơ đồ Mermaid: **{validation['diagram_count']}**",
        ]
        if pm_review and pm_review.summary_for_human:
            summary_lines.extend(["", f"✅ **PM đã kiểm duyệt cùng BA ({debate_round} vòng chỉnh sửa):** {pm_review.summary_for_human}"])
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
            lease_token=job.get("lease_token"),
        )
