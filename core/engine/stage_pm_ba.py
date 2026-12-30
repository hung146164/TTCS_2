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
from ..spec_kit import render_constitution
from .helpers import _build_metrics, _merge_usage
from .prompts import (
    BA_CHALLENGER_PROMPT,
    BA_SYSTEM_PROMPT,
    DiagramRepairBundle,
    PM_REVIEW_ARCHITECT_PROMPT,
    PM_REVIEW_BA_PROMPT,
    PM_SYSTEM_PROMPT,
)

MAX_PM_DEBATE_ROUNDS = 1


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

        oversight_mode = proj.get("oversight_mode", "steer")
        desc_text = str(proj.get("description") or "").strip()
        user_turns = sum(1 for m in history if m.get("sender") == "user")
        if oversight_mode == "autonomous" and proj["stage"] == 0 and not req_art:
            brief_clarity_hint = (
                "Dự án đang ở chế độ `autonomous` (Tự lái 1 mạch). "
                "KHÔNG chọn `intent='clarify'` để dừng hỏi người dùng: hãy tự chọn bộ mặc định hợp lý nhất theo chuẩn ngành, "
                "tóm tắt ngắn gọn trong `reply_to_user`, và chọn ngay `intent='dispatch_ba'`."
            )
        elif proj["stage"] == 0 and not req_art and not evidences and len(desc_text) < 180 and user_turns <= 1:
            brief_clarity_hint = (
                "Đề bài ban đầu còn rất ngắn và chưa có Evidence hay câu trả lời làm rõ từ người dùng. "
                "Nếu đây là game, app giọng nói/cảm biến, hoặc nghiệp vụ còn thiếu luật thắng-thua/điều khiển/nội dung: "
                "BẮT BUỘC hỏi 2-4 câu ngắn kèm gợi ý mặc định hợp lý (`intent='clarify'`) thay vì tự bịa luật kỳ dị!"
            )
        else:
            brief_clarity_hint = ""

        context = {
            "project": {
                "name": proj["name"],
                "product_type": proj["product_type"],
                "workspace_path": proj["workspace_path"],
                "description": proj["description"],
                "stage": proj["stage"],
                "oversight_mode": oversight_mode,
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

        self.store.add_event(
            project_id,
            "PM",
            "pm.thinking",
            "Đang phân tích ngữ cảnh dự án và suy luận phản hồi...",
            {
                "job_id": job["id"],
                "task_id": job["task_id"],
                "files_read": list(workspace_key_files.keys()),
                "evidence_count": len(evidences),
                "stage": proj["stage"],
                "resumed": use_pm_resume,
            },
        )
        pm_result, meta = await self.runner.invoke_json(**pm_invoke_kw)
        # Fencing check: if user cancelled this PM ticket while LLM was generating, do NOT post ghost reply or dispatch!
        if not self.store.verify_job_lease(job["id"], job.get("lease_token")):
            return
        elapsed = round(time.monotonic() - started, 1)

        new_pm_sid = str(meta.get("session_id") or "").strip()
        new_pm_wid = str(meta.get("worker_id") or "").strip()
        if new_pm_sid and (new_pm_sid != pm_sid or new_pm_wid != pm_wid):
            fresh_proj = self.store.get_project(project_id) or proj
            fresh_pol = dict(fresh_proj.get("policy_json") or policy_cur)
            fresh_pol["pm_session"] = {"session_id": new_pm_sid, "worker_id": new_pm_wid}
            self.store.update_project(project_id, policy_json=fresh_pol)

        actions = [f"{meta['connection_name']} · {meta['model']} · {elapsed}s", f"pm.intent={pm_result.intent}", f"job:{job['id']}"]
        if meta.get("resumed"):
            actions.append("pm.session_resumed")
        if (
            oversight_mode == "autonomous"
            and pm_result.intent == "clarify"
            and proj["stage"] == 0
            and not req_art
            and not self.store.has_active_job(project_id, "BA")
        ):
            pm_result.intent = "dispatch_ba"
            actions.append("autonomous.auto_dispatch_ba")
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
                    c_jobs = self.enqueue_owner_routed_bugfixes(
                        project_id,
                        bugs=[{"id": f"REQ-{seq_num:02d}", "severity": "high", "title": instr[:160], "repro_steps": instr}],
                        qa_logs="",
                        user_instruction=instr,
                        task_prefix="CODE-FIX",
                        title_prefix="Chỉnh sửa theo yêu cầu người dùng",
                    )
                    for cj in c_jobs:
                        actions.append(f"dispatch_coding({cj['task_id']})")
                else:
                    next_jobs = self.enqueue_ready_coding_tasks(project_id)
                    for nj in next_jobs:
                        actions.append(f"dispatch_coding({nj['task_id']})")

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

        self.store.add_event(
            project_id,
            "PM",
            "pm.completed",
            f"PM hoàn tất trong {elapsed}s · {pm_result.intent}",
            {
                "job_id": job["id"],
                "task_id": job["task_id"],
                "intent": pm_result.intent,
                "worker": meta["connection_name"],
                "model": meta["model"],
                "duration_s": elapsed,
                "resumed": bool(meta.get("resumed")),
                "usage": meta.get("usage") or {},
            },
        )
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
            "timeout_seconds": 600,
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
            fresh_proj = self.store.get_project(project_id) or proj
            fresh_pol = dict(fresh_proj.get("policy_json") or policy_cur)
            fresh_pol["pm_session"] = {"session_id": new_sid, "worker_id": new_wid}
            self.store.update_project(project_id, policy_json=fresh_pol)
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

        policy = proj.get("policy_json") or {}
        stack_spec_ba = get_runtime_stack(policy.get("runtime_stack"))
        studio_constitution = render_constitution(
            stack_spec_ba.id,
            product_type=proj.get("product_type", ""),
            hint_text=f"{proj.get('name', '')} {proj.get('description', '')}",
            workspace_dir=proj.get("workspace_path") or None,
            preset=policy.get("spec_kit_preset"),
        )
        context = {
            "project": {
                "name": proj["name"],
                "product_type": proj["product_type"],
                "description": proj["description"],
            },
            "studio_constitution": studio_constitution,
            "pm_assignment": job["payload_json"],
            "evidence": [{"code": e["code"], "kind": e["kind"], "title": e["title"], "content": e["content"][:3000]} for e in evidences],
            "conversation": [{"sender": m["sender"], "role": m["role"], "content": m["content"][:1000]} for m in history],
            "previous_requirement": prev_req["data_json"] if prev_req else None,
        }

        self._emit_progress(
            project_id,
            job,
            "1/3 Đang phân tích đề bài & soạn đặc tả Requirement (FR/AC + Sơ đồ Mermaid)…",
        )
        envelope, meta = await self.runner.invoke_json(
            role="BA",
            system_prompt=BA_SYSTEM_PROMPT,
            user_prompt=json.dumps(context, ensure_ascii=False, indent=2),
            output_type=BAResponseEnvelope,
            timeout_seconds=1800,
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
        mode = proj.get("oversight_mode", "steer")
        ba_obj: dict[str, Any] | None = None
        if envelope.objection:
            ba_obj = self.store.create_objection(
                project_id,
                raised_by="BA",
                target_artifact="requirement",
                target_ref=envelope.objection.target_ref,
                severity=envelope.objection.severity,
                reason=envelope.objection.reason,
                options=[opt.model_dump(mode="json") for opt in envelope.objection.options],
                debate_round=1,
            )
            actions.append(f"objection.escalated({ba_obj['code']})")

        blocking_q = validation["blocking_questions"]
        has_blocking_obj = bool(envelope.objection and envelope.objection.severity == "blocking")
        auto_resolved_q: list[tuple[str, str, str]] = []
        auto_resolved_obj_notes: list[str] = []

        if mode == "autonomous":
            if blocking_q:
                ev_lines: list[str] = []
                for q in blocking_q:
                    qid = str(q.get("id") or "Q")
                    qtxt = str(q.get("question") or "").strip()
                    chosen_default = (
                        (q.get("suggested_default") or "").strip()
                        or "Áp dụng phương án mặc định chuẩn công nghiệp, nhất quán với mô tả dự án."
                    )
                    auto_resolved_q.append((qid, qtxt, chosen_default))
                    ev_lines.append(f"- [{qid}] {qtxt}\n  → Mặc định đã chốt: {chosen_default}")
                self.store.add_evidence(
                    project_id,
                    kind="note",
                    title=f"Autonomous · Tự động chốt mặc định Cổng #1 (Requirement v{saved['version']})",
                    content="\n".join(ev_lines),
                )
                self.store.add_event(
                    project_id,
                    "Autonomous",
                    "autonomous.defaults_applied",
                    f"Autonomous tự động chốt {len(auto_resolved_q)} câu hỏi chặn theo gợi ý mặc định (Requirement v{saved['version']}).",
                    {
                        "job_id": job["id"],
                        "version": saved["version"],
                        "defaults": [
                            {"id": qid, "question": qtxt, "chosen_default": qdef}
                            for qid, qtxt, qdef in auto_resolved_q
                        ],
                    },
                )
                actions.append(f"autonomous.auto_defaults(count={len(auto_resolved_q)})")
                blocking_q = []

            if has_blocking_obj and ba_obj:
                opts = ba_obj.get("options_json") or ba_obj.get("options") or []
                chosen_opt = next((o for o in opts if o.get("recommended")), opts[0] if opts else None)
                if chosen_opt:
                    opt_id = str(chosen_opt.get("id") or "A")
                    opt_title = str(chosen_opt.get("title") or "")
                    self.store.resolve_objection(
                        project_id,
                        ba_obj["id"],
                        option_id=opt_id,
                        note=f"Chế độ autonomous tự động chọn phương án đề xuất: {opt_title}",
                        decided_by="Autonomous",
                    )
                    auto_resolved_obj_notes.append(f"`{ba_obj['code']}` → Option **{opt_id}** ({opt_title})")
                    actions.append(f"autonomous.resolve_objection({ba_obj['code']}={opt_id})")
                has_blocking_obj = False

            for o in self.store.list_objections(project_id):
                if o.get("status") != "resolved" and o.get("target_artifact") == "requirement":
                    if ba_obj and o.get("id") == ba_obj.get("id"):
                        continue
                    opts = o.get("options_json") or o.get("options") or []
                    chosen_opt = next((x for x in opts if x.get("recommended")), opts[0] if opts else None)
                    if chosen_opt:
                        opt_id = str(chosen_opt.get("id") or "A")
                        opt_title = str(chosen_opt.get("title") or "")
                        self.store.resolve_objection(
                            project_id,
                            o["id"],
                            option_id=opt_id,
                            note=f"Chế độ autonomous tự động chọn phương án đề xuất: {opt_title}",
                            decided_by="Autonomous",
                        )
                        auto_resolved_obj_notes.append(f"`{o['code']}` → Option **{opt_id}** ({opt_title})")
                        actions.append(f"autonomous.resolve_objection({o['code']}={opt_id})")

        # Internal Parallel Review Gate: PM (Human alignment) + optional distinct BA:challenger (AC/contradiction audit)
        # Focused Re-check on `debate_round >= 1`: only re-run reviewer(s) that requested revision in prior round!
        pm_review: PMReviewEnvelope | None = None
        pm_rev_meta: dict[str, Any] = {}
        challenger_review: PMReviewEnvelope | None = None
        challenger_meta: dict[str, Any] = {}
        if not blocking_q and not has_blocking_obj:
            prior_rev_list = list(ba_payload.get("reviewers_requested_revise") or []) if debate_round > 0 else []
            prior_issues_check = list(ba_payload.get("prior_issues_to_verify") or []) if debate_round > 0 else []
            run_pm_ba = (not prior_rev_list) or ("pm_review" in prior_rev_list)

            # Activate BA:challenger ONLY when explicitly assigned to a distinct worker/connection from PM
            has_distinct_challenger = False
            if hasattr(self.runner, "resolve_seat"):
                ch_conn, ch_seat_meta = self.runner.resolve_seat("BA", "challenger")
                pm_conn_b, _ = self.runner.resolve_seat("PM")
                if ch_conn and not (ch_seat_meta or {}).get("is_fallback"):
                    ch_cid = str(ch_conn.get("worker_id") or ch_conn.get("endpoint") or ch_conn.get("id") or "")
                    pm_cid = str((pm_conn_b or {}).get("worker_id") or (pm_conn_b or {}).get("endpoint") or (pm_conn_b or {}).get("id") or "")
                    if not pm_cid or ch_cid != pm_cid:
                        has_distinct_challenger = True
            run_challenger = has_distinct_challenger and ((not prior_rev_list) or ("ba_challenger" in prior_rev_list))

            ba_art_summary = {
                "version": saved["version"],
                "summary": envelope.summary,
                "problem_statement": req_data.get("problem_statement", ""),
                "screen_blueprints": (req_data.get("screen_blueprints") or [])[:6],
                "requirements": [
                    {
                        "id": r.get("id"),
                        "title": r.get("title"),
                        "acceptance_criteria": r.get("acceptance_criteria", []),
                    }
                    for r in (req_data.get("requirements") or [])
                ],
                **({"prior_issues_to_verify": prior_issues_check} if prior_issues_check else {}),
            }

            if run_pm_ba and run_challenger:
                self._emit_progress(
                    project_id,
                    job,
                    f"⚡ Đang chạy SONG SONG BA:challenger & PM kiểm duyệt Requirement v{saved['version']} (vòng {debate_round + 1}/{MAX_PM_DEBATE_ROUNDS + 1})…",
                )
            elif run_challenger:
                self._emit_progress(
                    project_id,
                    job,
                    f"BA:challenger đang kiểm tra lại các điểm đã góp ý ở Requirement v{saved['version']}…",
                )
            elif run_pm_ba:
                self._emit_progress(
                    project_id,
                    job,
                    f"PM đang đọc & kiểm duyệt Requirement v{saved['version']} cùng BA (vòng {debate_round + 1}/{MAX_PM_DEBATE_ROUNDS + 1})…",
                )

            async def _run_pm_ba_review() -> tuple[PMReviewEnvelope | None, dict[str, Any]]:
                if not run_pm_ba:
                    return None, {}
                return await self._pm_review_stage(
                    project_id=project_id,
                    job=job,
                    stage_role="BA",
                    debate_round=debate_round,
                    artifact_summary=ba_art_summary,
                )

            async def _run_ba_challenger() -> tuple[PMReviewEnvelope | None, dict[str, Any]]:
                if not run_challenger:
                    return None, {}
                ch_ctx = {
                    "debate_round": debate_round,
                    "can_revise": debate_round < MAX_PM_DEBATE_ROUNDS,
                    "project": {
                        "name": proj["name"],
                        "product_type": proj["product_type"],
                        "description": proj["description"][:1500],
                    },
                    "artifact_to_review": ba_art_summary,
                }
                sig_ch = inspect.signature(self.runner.invoke_json)
                ch_kw: dict[str, Any] = {
                    "role": "BA",
                    "system_prompt": BA_CHALLENGER_PROMPT,
                    "user_prompt": json.dumps(ch_ctx, ensure_ascii=False, indent=2),
                    "output_type": PMReviewEnvelope,
                    "timeout_seconds": 600,
                }
                if "seat" in sig_ch.parameters:
                    ch_kw["seat"] = "challenger"
                try:
                    res_c, meta_c = await self.runner.invoke_json(**ch_kw)
                    if isinstance(res_c, PMReviewEnvelope):
                        if debate_round >= MAX_PM_DEBATE_ROUNDS and res_c.verdict == "revise":
                            res_c = PMReviewEnvelope(
                                verdict="approve",
                                summary_for_human=res_c.summary_for_human,
                                issues=res_c.issues,
                                revision_instruction="",
                            )
                        return res_c, meta_c
                except Exception:
                    return None, {}
                return None, {}

            (pm_review, pm_rev_meta), (challenger_review, challenger_meta) = await asyncio.gather(
                _run_pm_ba_review(),
                _run_ba_challenger(),
            )
            if not self.store.verify_job_lease(job["id"], job.get("lease_token")):
                return

            if challenger_review is not None:
                is_ch_rev = challenger_review.verdict == "revise" and debate_round < MAX_PM_DEBATE_ROUNDS
                self.store.add_event(
                    project_id,
                    "BA",
                    "ba.challenger_revise" if is_ch_rev else "ba.challenger_confirmed",
                    (
                        f"🛡️ BA:challenger ({challenger_meta.get('connection_name') or 'challenger'}) phát hiện {len(challenger_review.issues)} điểm cần siết ở Requirement v{saved['version']}: {challenger_review.summary_for_human[:160]}"
                        if is_ch_rev
                        else f"🛡️ BA:challenger ({challenger_meta.get('connection_name') or 'challenger'}) xác nhận Requirement v{saved['version']}: {challenger_review.summary_for_human[:160]}"
                    ),
                    {"job_id": job["id"], "debate_round": debate_round, "issues": challenger_review.issues},
                )
                actions.append(f"ba.challenger={challenger_review.verdict}")

            ba_revisers: list[str] = []
            if pm_review and pm_review.verdict == "revise":
                ba_revisers.append("pm_review")
            if challenger_review and challenger_review.verdict == "revise":
                ba_revisers.append("ba_challenger")

            if ba_revisers and debate_round < MAX_PM_DEBATE_ROUNDS:
                next_round = debate_round + 1
                combined_ba_issues: list[str] = []
                feedback_ba_parts: list[str] = []
                if pm_review and pm_review.verdict == "revise":
                    combined_ba_issues.extend(pm_review.issues[:4])
                    feedback_ba_parts.append("Phản biện PM: " + (pm_review.revision_instruction or "; ".join(pm_review.issues)))
                    self.store.add_event(
                        project_id,
                        "PM",
                        "pm.review_ba_revise",
                        f"PM phản biện BA vòng {next_round}/{MAX_PM_DEBATE_ROUNDS}: phát hiện {len(pm_review.issues)} điểm cần sửa trước khi trình Human.",
                        {"job_id": job["id"], "debate_round": next_round, "issues": pm_review.issues},
                    )
                if challenger_review and challenger_review.verdict == "revise":
                    combined_ba_issues.extend(challenger_review.issues[:4])
                    feedback_ba_parts.append("Phản biện BA:challenger: " + (challenger_review.revision_instruction or "; ".join(challenger_review.issues)))

                seq_num = len(self.store.list_jobs(project_id)) + 1
                rev_job = self.store.enqueue_job(
                    project_id,
                    task_id=f"BA-REV-{seq_num:02d}",
                    role="BA",
                    title=f"Chỉnh sửa Requirement theo phản biện nội bộ (vòng {next_round}/{MAX_PM_DEBATE_ROUNDS})",
                    payload={
                        "kind": "generate_requirement",
                        "scope_brief": ba_payload.get("scope_brief") or proj["description"],
                        "focus_points": list(ba_payload.get("focus_points") or []) + combined_ba_issues[:6],
                        "user_message": ba_payload.get("user_message") or "",
                        "pm_feedback": "\n".join(feedback_ba_parts),
                        "debate_round": next_round,
                        "reviewers_requested_revise": ba_revisers,
                        "prior_issues_to_verify": combined_ba_issues[:6],
                        "force": True,
                    },
                )
                actions.append(f"pm.review_ba=revise(round={next_round}/{MAX_PM_DEBATE_ROUNDS})")
                actions.append(f"dispatch_ba({rev_job['task_id']})")
                issues_md = "\n".join(f"- {it}" for it in combined_ba_issues[:6])
                rev_summary = " ".join(
                    s for s in [
                        pm_review.summary_for_human if (pm_review and pm_review.verdict == "revise") else "",
                        challenger_review.summary_for_human if (challenger_review and challenger_review.verdict == "revise") else "",
                    ] if s
                )
                self.store.add_message(
                    project_id,
                    sender="pm",
                    role="PM",
                    content=(
                        f"🔄 **Kiểm duyệt nội bộ BA (vòng {next_round}/{MAX_PM_DEBATE_ROUNDS})** — chưa trình bạn duyệt vội vì phát hiện điểm cần siết lại:\n\n"
                        f"{rev_summary}\n"
                        + (f"\n{issues_md}\n" if issues_md else "")
                        + f"\n→ Đã yêu cầu phòng **BA** chỉnh sửa (`{rev_job['task_id']}`) rồi báo lại cho bạn chốt."
                    ),
                    actions=actions,
                )
                self.notify()
                merged_usage = _merge_usage(_merge_usage(meta.get("usage"), pm_rev_meta.get("usage")), challenger_meta.get("usage"))
                self.store.complete_job(
                    job["id"],
                    worker_name=meta["connection_name"],
                    model_used=meta["model"],
                    result={
                        "artifact_id": saved["id"],
                        "version": saved["version"],
                        "pm_review": pm_review.model_dump(mode="json") if pm_review else None,
                        "ba_challenger": challenger_review.model_dump(mode="json") if challenger_review else None,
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
        if auto_resolved_q:
            summary_lines.append("")
            summary_lines.append("🤖 **Chế độ `autonomous` đã tự động chốt câu hỏi theo gợi ý mặc định:**")
            for qid, qtxt, qdef in auto_resolved_q:
                summary_lines.append(f"- `{qid}`: {qtxt} → *{qdef}*")
        if auto_resolved_obj_notes:
            summary_lines.append("")
            summary_lines.append(
                "🤖 **Chế độ `autonomous` đã tự động chọn phương án đề xuất cho phiếu phản biện:** "
                + "; ".join(auto_resolved_obj_notes)
            )
        if blocking_q:
            summary_lines.append("")
            summary_lines.append("Các câu hỏi cần bạn làm rõ trước khi chốt:")
            for q in blocking_q:
                hint = f" *(gợi ý: {q['suggested_default']})*" if q.get("suggested_default") else ""
                summary_lines.append(f"- `{q['id']}`: {q['question']}{hint}")
            actions.append("clarify_blocking_questions()")
        elif auto_gate1:
            self.store.approve_artifact(project_id, "requirement", auto_mode=mode)
            cur_tc = (proj.get("tech_constraints") or "").strip()
            default_tech = (
                cur_tc
                if (cur_tc and "tự đề xuất" not in cur_tc.lower())
                else stack_spec_ba.default_tech_constraints
            )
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
