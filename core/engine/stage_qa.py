"""
Domain: Stage 4 (Independent Creator-vs-Verifier QA Cấp 2 + Air-gapped Playwright BrowserEnv).
Public: QAStageMixin (_run_qa_job)
Depends: core.contracts, core.docker_sandbox, core.runtime_stacks, core.engine.prompts
CalledBy: core.engine.dispatcher.OrchestrationEngine.process_job
"""
from __future__ import annotations

import asyncio
import inspect
import json
import re
import time
from typing import Any

from ..coding_squad import can_reuse_coding_verify_for_qa
from ..contracts import (
    AdversarialQAPlanEnvelope,
    FRCheckItem,
    QABugItem,
    QAResponseEnvelope,
)
from ..docker_sandbox import FLUTTER_WEB_OFFLINE_FONT_CMD
from ..qa_triage import build_fail_fast_bugs, build_human_uat_checklist, compute_input_hash
from ..runtime_stacks import get_runtime_stack
from ..spec_kit import evaluate_qa_convergence, render_constitution
from .helpers import _build_metrics, _merge_usage
from .prompts import QA_ADVERSARIAL_SYSTEM_PROMPT, QA_SYSTEM_PROMPT

MAX_VISUAL_POLISH_CYCLES = 1


class QAStageMixin:
    async def _run_qa_job(self, job: dict[str, Any]) -> None:
        started = time.monotonic()
        project_id = job["project_id"]
        proj = self.store.get_project(project_id)
        if not proj:
            self.store.fail_job(job["id"], error="Dự án không tồn tại", block=True)
            return

        policy = proj.get("policy_json") or {}
        stack_spec = get_runtime_stack(policy.get("runtime_stack"))
        req_art = self.store.get_latest_artifact(project_id, "requirement")
        api_art = self.store.get_latest_artifact(project_id, "api_contract")
        adr_art = self.store.get_latest_artifact(project_id, "adr")
        dep_art = self.store.get_latest_artifact(project_id, "deployment_manifest")
        repo_snapshot = await asyncio.to_thread(self.workspace_mgr.get_repo_snapshot, project_id, max_total_chars=30000)
        safe_pid = project_id
        file_tree = repo_snapshot["file_tree"]
        is_flutter = bool(stack_spec.supports_flutter or "pubspec.yaml" in file_tree)
        allow_browser = str(policy.get("allow_browser_qa", "allow")) == "allow"
        prev_test_art = self.store.get_latest_artifact(project_id, "test_result")
        payload_qa = job.get("payload_json") or {}
        try:
            git_head_sha = await asyncio.to_thread(self.workspace_mgr.get_head_sha, self.workspace_mgr.root / safe_pid)
        except Exception:
            git_head_sha = ""
        qa_input_hash = compute_input_hash(
            git_head_sha,
            req_art["version"] if req_art else 0,
            is_flutter,
            allow_browser,
            sorted(file_tree[:80]),
        )
        prev_test_data = (prev_test_art.get("data_json") or {}) if prev_test_art else {}
        # Only hit 0-token hash cache when HEAD SHA & artifacts match AND Flutter `build/web` is not stale!
        repo_dir_check = self.workspace_mgr.root / safe_pid
        repo_web_index = repo_dir_check / "build" / "web" / "index.html"
        repo_web_js = repo_dir_check / "build" / "web" / "main.dart.js"
        web_build_fresh = repo_web_index.is_file()
        if is_flutter and web_build_fresh and repo_web_js.is_file():
            try:
                web_mtime = repo_web_js.stat().st_mtime
                lib_dir = repo_dir_check / "lib"
                newest_src_mtime = 0.0
                if lib_dir.is_dir():
                    for p_src in lib_dir.rglob("*.dart"):
                        newest_src_mtime = max(newest_src_mtime, p_src.stat().st_mtime)
                pub_f = repo_dir_check / "pubspec.yaml"
                if pub_f.is_file():
                    newest_src_mtime = max(newest_src_mtime, pub_f.stat().st_mtime)
                if newest_src_mtime > web_mtime + 1.0:
                    web_build_fresh = False
            except OSError:
                pass
        if (
            prev_test_art
            and not payload_qa.get("force")
            and bool(prev_test_data.get("passed"))
            and prev_test_data.get("input_hash") == qa_input_hash
            and git_head_sha
            and (not is_flutter or not allow_browser or web_build_fresh)
        ):
            elapsed_hit = round(time.monotonic() - started, 1)
            self.store.add_event(
                project_id,
                "QA",
                "qa.hash_cache_hit",
                f"0-Token QA Hash Cache HIT ({git_head_sha[:8]}): mã nguồn & đặc tả không đổi — tái dùng kết quả QA PASS v{prev_test_art['version']}.",
                {"job_id": job["id"], "input_hash": qa_input_hash, "git_head_sha": git_head_sha},
            )
            self.store.complete_job(
                job["id"],
                worker_name="Hash Cache (0-token)",
                model_used="0-token-cache",
                result={"artifact_id": prev_test_art["id"], "passed": True, "cached": True, "duration_s": elapsed_hit},
                metrics=_build_metrics({"usage": {}, "llm_calls": 0}, elapsed_hit, extra={"cache_hit": True}),
                lease_token=job.get("lease_token"),
            )
            return

        has_py = any(f.endswith(".py") for f in file_tree)
        has_py_tests = any(
            (f.startswith("tests/") or "/tests/" in f or f.split("/")[-1].startswith("test_")) and f.endswith(".py")
            for f in file_tree
        )
        has_pkg = "package.json" in file_tree
        qa_cmds: list[str] = []
        if is_flutter:
            # Phase 1: if network_install=allow, ensure pub packages are cached online BEFORE `--network none` verify!
            if policy.get("network_install") == "allow" and self.sandbox.enabled and hasattr(self.sandbox, "run_install"):
                await asyncio.to_thread(
                    self.sandbox.run_install,
                    project_id=project_id,
                    workdir_rel=safe_pid,
                    commands=["flutter pub get"],
                    timeout_seconds=300,
                    image=stack_spec.sandbox_image,
                )
            qa_cmds.extend([
                "flutter pub get --offline",
                "flutter analyze --no-fatal-infos --no-pub",
                "flutter test --no-pub",
                "flutter build web --no-wasm-dry-run --no-web-resources-cdn --no-pub",
                FLUTTER_WEB_OFFLINE_FONT_CMD,
            ])
        else:
            if policy.get("network_install") == "allow" and self.sandbox.enabled and hasattr(self.sandbox, "run_install"):
                qa_install_cmds: list[str] = []
                if "requirements.txt" in file_tree and not (repo_dir_check / ".py_deps").is_dir():
                    qa_install_cmds.append(
                        f"mkdir -p /workspaces/{safe_pid}/.py_deps && pip install --no-cache-dir --upgrade --target /workspaces/{safe_pid}/.py_deps -r requirements.txt"
                    )
                if has_pkg and not (repo_dir_check / "node_modules").is_dir():
                    qa_install_cmds.append("npm install --no-audit --no-fund")
                if qa_install_cmds:
                    await asyncio.to_thread(
                        self.sandbox.run_install,
                        project_id=project_id,
                        workdir_rel=safe_pid,
                        commands=qa_install_cmds,
                        timeout_seconds=300,
                        image=stack_spec.sandbox_image,
                    )
            if has_py:
                qa_cmds.append("python3 -m compileall -q .")
            if has_py_tests:
                qa_cmds.append("pytest -v")
            elif has_pkg:
                qa_cmds.append("npm test --if-present")
        if not qa_cmds:
            qa_cmds.append("ls -la")

        acc_usage = _merge_usage(None, None)
        qa_llm_calls = 0

        # Fast-Path 0-Token Reuse: if Coding JUST passed Docker Sandbox verify on this exact `git_head_sha`
        # without `main` advancing, skip duplicate code analyze/test! For Flutter UI, also verify `build/web`
        # is not stale relative to `lib/` so Playwright NEVER audits an outdated screen bundle.
        src_art_qa = self.store.get_latest_artifact(project_id, "source_code")
        src_data_qa = (src_art_qa.get("data_json") or {}) if src_art_qa else {}
        reuse_ok, reuse_reason = can_reuse_coding_verify_for_qa(
            src_data_qa,
            git_head_sha,
            is_flutter=is_flutter,
            repo_has_web_build=web_build_fresh,
        )
        if reuse_ok and not payload_qa.get("force"):
            cached_v = dict(src_data_qa.get("latest_verify") or {})
            sandbox_res = {
                "ok": True,
                "exit_code": int(cached_v.get("exit_code") or 0),
                "logs": str(cached_v.get("logs") or "Reused verified Coding Docker Sandbox result on matching HEAD SHA."),
                "duration_s": 0.0,
                "mode": f"coding_verify_cache:{reuse_reason}",
            }
            self._emit_progress(
                project_id,
                job,
                f"1/4 ⚡ Tái dùng kết quả Coding Sandbox PASS trên cùng commit `{git_head_sha[:7]}` (tiết kiệm ~120s build lặp)!",
            )
            self.store.add_event(
                project_id,
                "QA",
                "qa.coding_verify_reused",
                f"⚡ Tái dùng kết quả Coding Sandbox PASS ({git_head_sha[:7]}) — bỏ qua chạy lặp `{stack_spec.id}` verify trong QA.",
                {"job_id": job["id"], "git_head_sha": git_head_sha, "reason": reuse_reason},
            )
        elif is_flutter and not web_build_fresh and reuse_reason == "missing_web_build_artifact" and allow_browser:
            # Coding already passed `flutter analyze` + `flutter test` on this exact HEAD SHA; only compile fresh `build/web` for Screen QA!
            web_only_cmds = [
                "flutter pub get --offline",
                "flutter build web --no-wasm-dry-run --no-web-resources-cdn --no-pub",
                FLUTTER_WEB_OFFLINE_FONT_CMD,
            ]
            self._emit_progress(
                project_id,
                job,
                f"1/4 ⚡ Code test đã PASS ở Coding ({git_head_sha[:7]}) — chỉ biên dịch mới `build/web` để QA Màn hình kiểm thử đúng giao diện vừa code…",
            )
            sandbox_res = await asyncio.to_thread(
                self.sandbox.run_verify,
                project_id=project_id,
                workdir_rel=safe_pid,
                commands=web_only_cmds,
                timeout_seconds=480,
                image=stack_spec.sandbox_image,
            )
            if sandbox_res.get("ok"):
                self.store.add_event(
                    project_id,
                    "QA",
                    "qa.coding_verify_reused",
                    f"⚡ Tái dùng kết quả Code test PASS ({git_head_sha[:7]}) & đã biên dịch mới `build/web` cho QA Màn hình.",
                    {"job_id": job["id"], "git_head_sha": git_head_sha, "reason": "rebuilt_fresh_web_bundle"},
                )
        else:
            self._emit_progress(project_id, job, f"1/4 Chạy kiểm thử nền (Coding tests) trong Docker Sandbox ({stack_spec.id}): {' && '.join(qa_cmds)}")
            sandbox_res = await asyncio.to_thread(
                self.sandbox.run_verify,
                project_id=project_id,
                workdir_rel=safe_pid,
                commands=qa_cmds,
                timeout_seconds=600 if is_flutter else 300,
                image=stack_spec.sandbox_image,
            )

        req_data = (req_art["data_json"] or {}) if req_art else {}
        adr_data = (adr_art["data_json"] or {}) if adr_art else {}
        api_data = (api_art["data_json"] or {}) if api_art else {}
        template_routes = ["/"] if is_flutter else await asyncio.to_thread(self._extract_template_routes, project_id)
        auto_start_cmd = (
            "python3 -m http.server 8000 --bind 0.0.0.0 -d build/web"
            if is_flutter
            else self._detect_web_start_command(project_id, file_tree, dep_art)
        )

        base_context = {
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
            "discovered_template_routes": template_routes,
            "detected_start_command": auto_start_cmd,
            "repo_snapshot": repo_snapshot,
        }

        is_retest = bool((job.get("payload_json") or {}).get("retest"))
        qa_mode = str(policy.get("qa_mode") or "screen_only").strip().lower()
        enable_adversarial_code_qa = qa_mode == "adversarial_code"

        # Step 2/4: Code QA now lives inside Coding; by default (`screen_only`) QA focuses 100% on
        # On-Screen Functional & Non-Functional testing (Playwright + Visual/UX inspection).
        adversarial_run: dict[str, Any] = {
            "ok": True,
            "skipped": True,
            "reason": "Bỏ qua QA Cấp 2 vì T0 Sandbox đang FAIL (Fail-Fast 0-token)"
            if not sandbox_res["ok"]
            else (
                "QA Code đã gộp về phòng Coding — QA chỉ tập trung kiểm thử trên màn hình (chức năng & phi chức năng)"
                if not enable_adversarial_code_qa
                else (
                    "Chế độ Retest nhanh: dùng kết quả Coding + BrowserEnv trên màn hình"
                    if is_retest
                    else (
                        "Dự án Flutter/non-Python kiểm thử bằng test native + Playwright (không chạy pytest)"
                        if (is_flutter or not stack_spec.supports_python)
                        else "Không sinh thêm test phản biện"
                    )
                )
            ),
            "logs": "",
            "duration_s": 0.0,
        }
        adv_plan: AdversarialQAPlanEnvelope | None = None
        if enable_adversarial_code_qa and sandbox_res["ok"] and has_py and stack_spec.supports_python and not is_flutter and not is_retest:
            self._emit_progress(project_id, job, "2/4 QA Cấp 2 (Creator vs. Verifier): sinh bộ test phản biện độc lập trên worktree riêng…")
            try:
                adv_res, adv_meta = await self.runner.invoke_json(
                    role="QA",
                    system_prompt=QA_ADVERSARIAL_SYSTEM_PROMPT,
                    user_prompt=json.dumps(base_context, ensure_ascii=False, indent=2),
                    output_type=AdversarialQAPlanEnvelope,
                    timeout_seconds=600,
                )
                acc_usage = _merge_usage(acc_usage, adv_meta.get("usage"))
                qa_llm_calls += int(adv_meta.get("llm_calls") or 1)
                if isinstance(adv_res, AdversarialQAPlanEnvelope):
                    adv_plan = adv_res
            except Exception as adv_exc:
                adversarial_run = {
                    "ok": True,
                    "skipped": True,
                    "reason": f"Bỏ qua sinh test phản biện ({str(adv_exc)[:180]})",
                    "logs": "",
                    "duration_s": 0.0,
                }

        if adv_plan and adv_plan.test_file_content.strip():
            qa_wt_id = f"QA-ADV-{job['id'][:6]}"
            async with self._git_lock(project_id):
                qa_wt_dir, qa_rel_workdir = await asyncio.to_thread(
                    self.workspace_mgr.create_task_worktree, project_id, qa_wt_id, proj["name"]
                )
            try:
                adv_test_path = qa_wt_dir / "tests_qa_adversarial" / "test_adversarial_qa.py"
                adv_test_path.parent.mkdir(parents=True, exist_ok=True)
                adv_test_path.write_text(adv_plan.test_file_content, encoding="utf-8")
                adv_res_run = await asyncio.to_thread(
                    self.sandbox.run_verify,
                    project_id=project_id,
                    workdir_rel=qa_rel_workdir,
                    commands=["pytest -v tests_qa_adversarial/test_adversarial_qa.py"],
                    timeout_seconds=300,
                    image=stack_spec.sandbox_image,
                )
                adversarial_run = {
                    "ok": bool(adv_res_run["ok"]),
                    "skipped": False,
                    "summary": adv_plan.summary,
                    "exit_code": adv_res_run["exit_code"],
                    "duration_s": adv_res_run["duration_s"],
                    "logs": adv_res_run["logs"][-6000:],
                }
                self.store.add_event(
                    project_id,
                    "QA",
                    "qa.adversarial_completed",
                    f"QA Cấp 2 (Adversarial Verifier): {'PASS' if adversarial_run['ok'] else 'FAIL'} ({adversarial_run['duration_s']}s)",
                    {"job_id": job["id"], "ok": adversarial_run["ok"], "exit_code": adversarial_run["exit_code"]},
                )
            finally:
                async with self._git_lock(project_id):
                    await asyncio.to_thread(self.workspace_mgr.cleanup_worktree, project_id, qa_wt_id)

        # Step 3/4: Phase 4 BrowserEnv Playwright Headless Audit (T1 — only run if T0 Sandbox PASS!)
        native_only_retest = bool(is_retest and is_flutter and src_data_qa.get("latest_native_only"))
        browser_qa_run: dict[str, Any] = {
            "ok": True,
            "skipped": True,
            "reason": "Bỏ qua BrowserEnv vì T0 Sandbox đang FAIL (Fail-Fast 0-token)"
            if not sandbox_res["ok"]
            else (
                "⚡ Bỏ qua Playwright Web QA vì bản vá chỉ sửa mã Native Android/iOS (không thay đổi Dart/Web)"
                if native_only_retest
                else "Tắt bởi policy hoặc chưa có web entrypoint"
            ),
            "issues": [],
            "pages": [],
            "screenshots": [],
        }
        if native_only_retest and sandbox_res["ok"]:
            self.store.add_event(
                project_id,
                "QA",
                "qa.native_only_web_skipped",
                "⚡ Diff chỉ sửa mã Native (Android/iOS) — bỏ qua Playwright Web QA thừa trong Retest.",
                {"job_id": job["id"], "changed_files": (src_data_qa.get("latest_changed_files") or [])[:10]},
            )
        eff_start_cmd = (adv_plan.start_command.strip() if adv_plan and adv_plan.start_command.strip() else auto_start_cmd)
        if sandbox_res["ok"] and allow_browser and not native_only_retest and eff_start_cmd and self.sandbox.enabled and hasattr(self.sandbox, "run_browser_qa"):
            audit_routes: list[str] = list(template_routes)
            if adv_plan:
                for r in adv_plan.routes_to_audit:
                    rr = str(r or "").strip()
                    if rr.startswith("/") and rr not in audit_routes:
                        audit_routes.append(rr)
            browser_checks = [c.model_dump(mode="json") for c in (adv_plan.browser_checks if adv_plan else [])]
            # Extract seed login credentials from project description / requirement so Playwright can test protected routes
            seed_creds: list[dict[str, str]] = []
            cred_blob = f"{proj.get('description') or ''}\n{json.dumps(req_data, ensure_ascii=False)[:4000]}"
            for m_cred in re.finditer(r"`?([a-zA-Z0-9_.@-]{3,32})\s*/\s*([a-zA-Z0-9_!@#$%^&*.-]{4,32})`?", cred_blob):
                u_cand, p_cand = m_cred.group(1), m_cred.group(2)
                if "/" in u_cand or u_cand.lower() in ("http", "https", "api", "get", "post", "put", "delete", "utf-8", "json", "text", "web", "app"):
                    continue
                if any(ch.isdigit() for ch in p_cand) or u_cand.lower() in ("admin", "user", "staff", "giaovu", "teacher", "demo", "manager"):
                    if not any(c["username"] == u_cand for c in seed_creds):
                        seed_creds.append({"username": u_cand, "password": p_cand})
            self._emit_progress(
                project_id,
                job,
                f"3/4 BrowserEnv Playwright (Chromium --network none): kiểm thử {len(audit_routes)} trang & chụp bằng chứng…",
            )
            try:
                sig_bqa = inspect.signature(self.sandbox.run_browser_qa)
                bqa_kw: dict[str, Any] = {
                    "project_id": project_id,
                    "workdir_rel": safe_pid,
                    "start_command": eff_start_cmd,
                    "routes_to_audit": audit_routes,
                    "browser_checks": browser_checks,
                    "mobile_viewport": is_flutter,
                    "timeout_seconds": 300,
                }
                if "login_credentials" in sig_bqa.parameters:
                    bqa_kw["login_credentials"] = seed_creds[:4]
                browser_qa_run = await asyncio.to_thread(
                    self.sandbox.run_browser_qa,
                    **bqa_kw,
                )
                inter_rep = browser_qa_run.get("interactions") or {}
                inter_run = int(inter_rep.get("flows_run") or 0)
                inter_pass = int(inter_rep.get("flows_passed") or 0)
                self.store.add_event(
                    project_id,
                    "QA",
                    "qa.browser_completed",
                    f"BrowserEnv Playwright: {'PASS' if browser_qa_run.get('ok') else 'FAIL'} "
                    f"({browser_qa_run.get('pages_checked', 0)} trang"
                    + (f", {inter_pass}/{inter_run} luồng bấm thử" if inter_run else "")
                    + f", {len(browser_qa_run.get('issues') or [])} lỗi, {len(browser_qa_run.get('screenshots') or [])} ảnh)",
                    {
                        "job_id": job["id"],
                        "ok": browser_qa_run.get("ok"),
                        "pages_checked": browser_qa_run.get("pages_checked", 0),
                        "interactions_run": inter_run,
                        "interactions_passed": inter_pass,
                        "issues": len(browser_qa_run.get("issues") or []),
                        "screenshots": len(browser_qa_run.get("screenshots") or []),
                    },
                )
            except Exception as br_exc:
                err_txt = str(br_exc)
                if "No such image" in err_txt or "404" in err_txt:
                    browser_qa_run = {
                        "ok": True,
                        "skipped": True,
                        "infra_missing_image": True,
                        "missing_image": "ai-orchestrator-sandbox-qa:latest",
                        "reason": "Chưa build image `ai-orchestrator-sandbox-qa:latest` (chạy `docker compose --profile images build sandbox-qa`).",
                        "issues": [],
                        "pages": [],
                        "screenshots": [],
                    }
                else:
                    browser_qa_run = {
                        "ok": False,
                        "skipped": False,
                        "issues": [{"severity": "high", "kind": "browser_error", "route": "/", "title": "Lỗi chạy Playwright BrowserEnv", "detail": err_txt[:400]}],
                        "pages": [],
                        "screenshots": [],
                    }

        self._emit_progress(
            project_id,
            job,
            f"4/4 Tổng hợp Verifier (Coding={'PASS' if sandbox_res['ok'] else 'FAIL'} · "
            f"QA Cấp 2={'SKIP' if adversarial_run.get('skipped') else ('PASS' if adversarial_run['ok'] else 'FAIL')} · "
            f"BrowserEnv={'SKIP' if browser_qa_run.get('skipped') else ('PASS' if browser_qa_run.get('ok') else 'FAIL')})…",
            sandbox_res["logs"][-3000:],
        )

        context = {
            **base_context,
            "sandbox_test_run": {
                "commands": qa_cmds,
                "ok": sandbox_res["ok"],
                "exit_code": sandbox_res["exit_code"],
                "logs": sandbox_res["logs"][-5000:],
            },
            "adversarial_test_run": {
                "ok": adversarial_run.get("ok", True),
                "skipped": adversarial_run.get("skipped", True),
                "logs": str(adversarial_run.get("logs", ""))[-4000:],
            },
            "browser_qa_run": {
                "ok": browser_qa_run.get("ok", True),
                "skipped": browser_qa_run.get("skipped", True),
                "reason": browser_qa_run.get("reason", ""),
                "infra_missing_image": bool(browser_qa_run.get("infra_missing_image")),
                "pages": browser_qa_run.get("pages") or [],
                "interactions": browser_qa_run.get("interactions") or {},
                "issues": browser_qa_run.get("issues") or [],
                "console_errors": browser_qa_run.get("console_errors") or [],
                "failed_requests": browser_qa_run.get("failed_requests") or [],
            },
            "studio_constitution": render_constitution(
                stack_spec.id,
                product_type=proj.get("product_type", ""),
                hint_text=f"{proj.get('name', '')} {proj.get('description', '')}",
                workspace_dir=proj.get("workspace_path") or None,
                preset=policy.get("spec_kit_preset"),
                max_chars=2000,
            ),
        }

        if browser_qa_run.get("infra_missing_image"):
            context["infra_notice"] = (
                "BrowserEnv Playwright bị bỏ qua do máy chủ chưa build image `ai-orchestrator-sandbox-qa:latest` "
                "(lỗi hạ tầng, KHÔNG phải lỗi code của Dev). TUYỆT ĐỐI KHÔNG tạo bug severity critical/high hay đánh fail FR "
                "chỉ vì thiếu ảnh chụp trình duyệt; nếu `sandbox_test_run.ok == true`, hãy chấm `passed=true` dựa trên kết quả kiểm thử tự động "
                "và ghi khuyến nghị chạy `docker compose --profile images build sandbox-qa` vào `recommendations`."
            )

        prev_visual_score = prev_test_data.get("visual_ux_score")
        prev_visual_fails = int(prev_test_data.get("visual_fail_count") or 0)
        prev_failed_visual = (
            isinstance(prev_visual_score, (int, float))
            and prev_visual_score < 6
            and not bool(prev_test_data.get("visual_capped"))
        )

        # Collect captured `.qa_evidence/*.png` multi-screen screenshots (Home + Interactive flows) for Multimodal Visual & UX Critique Gate (T2)
        qa_abs_images: list[str] = []
        qa_rel_images: list[str] = []
        repo_dir_qa = self.workspace_mgr.root / safe_pid
        if not browser_qa_run.get("skipped") and (browser_qa_run.get("screenshots") or []):
            for shot in (browser_qa_run.get("screenshots") or [])[:4]:
                fname = str((shot or {}).get("filename") or "").strip()
                if not fname or "/" in fname or "\\" in fname or ".." in fname:
                    continue
                cand_p = repo_dir_qa / ".qa_evidence" / fname
                if cand_p.is_file():
                    qa_abs_images.append(str(cand_p))
                    qa_rel_images.append(f"{safe_pid}/.qa_evidence/{fname}")

        t1_has_blocking = (
            not browser_qa_run.get("skipped")
            and (
                not browser_qa_run.get("ok")
                or any(str(i.get("severity") or "high") in ("critical", "high") for i in (browser_qa_run.get("issues") or []))
            )
        )
        t0_t1_failed = (not sandbox_res["ok"]) or t1_has_blocking

        det_all_pass = (
            bool(sandbox_res.get("ok"))
            and bool(adversarial_run.get("skipped") or adversarial_run.get("ok"))
            and bool(browser_qa_run.get("skipped") or (browser_qa_run.get("ok") and not (browser_qa_run.get("issues") or [])))
        )

        if t0_t1_failed:
            # Rule 2 (Fail-Fast 0-Token Pyramid): T0 or T1 already caught concrete failures -> skip ALL QA LLM calls!
            ff_bugs = await asyncio.to_thread(
                build_fail_fast_bugs,
                sandbox_res=sandbox_res,
                browser_qa_run=browser_qa_run,
                commands=qa_cmds,
                workdir=repo_dir_qa,
            )
            failed_tier = "T0 (Docker Sandbox)" if not sandbox_res["ok"] else "T1 (BrowserEnv Playwright)"
            qa_res = QAResponseEnvelope(
                summary=(
                    f"Fail-Fast 0-Token ở tầng {failed_tier}: phát hiện {len(ff_bugs)} lỗi kỹ thuật xác định — "
                    "bỏ qua lượt gọi LLM QA để tiết kiệm token và trả thẳng về Coding sửa."
                ),
                passed=False,
                fr_checks=[],
                bugs=ff_bugs,
            )
            meta = {"connection_name": "Deterministic QA Gate", "provider": "builtin", "model": "0-token-fail-fast", "usage": {}, "llm_calls": 0}
            self.store.add_event(
                project_id,
                "QA",
                "qa.fail_fast_t0_t1",
                f"Fail-Fast 0-Token ({failed_tier}): đóng gói {len(ff_bugs)} bug xác định mà không tốn 1 token LLM QA nào!",
                {"job_id": job["id"], "tier": failed_tier, "bug_count": len(ff_bugs)},
            )
        elif is_retest and det_all_pass and not prev_failed_visual and not qa_abs_images:
            fr_items = [
                FRCheckItem(fr_id=str(r.get("id") or "FR"), status="pass", evidence="0-token Retest Fast-Pass: không có ảnh màn hình mới cần soi, các chốt chặn xác định đều PASS 0 lỗi.")
                for r in ((req_art["data_json"] or {}).get("requirements") or [])[:20]
            ] if req_art else []
            qa_res = QAResponseEnvelope(
                summary=(
                    f"Kiểm thử lại (Retest) đạt 100% qua các chốt chặn xác định (0-token Fast-Pass): "
                    f"Sandbox PASS ({sandbox_res.get('duration_s', 0)}s)"
                    + ("" if browser_qa_run.get("skipped") else f", BrowserEnv PASS ({browser_qa_run.get('pages_checked', 0)} trang, 0 lỗi)")
                    + "."
                ),
                passed=True,
                fr_checks=fr_items,
                bugs=[],
            )
            meta = {"connection_name": "Deterministic QA Gate", "provider": "builtin", "model": "0-token-retest-pass", "usage": {}, "llm_calls": 0}
            self.store.add_event(
                project_id,
                "QA",
                "qa.retest_fast_pass",
                "0-Token QA Retest Fast-Pass: toàn bộ kiểm thử xác định PASS — bỏ qua lượt gọi LLM tổng hợp.",
                {"job_id": job["id"], "sandbox_duration_s": sandbox_res.get("duration_s", 0)},
            )
        else:
            qa_invoke_kw: dict[str, Any] = {
                "role": "QA",
                "system_prompt": QA_SYSTEM_PROMPT,
                "user_prompt": json.dumps(context, ensure_ascii=False, indent=2),
                "output_type": QAResponseEnvelope,
                "timeout_seconds": 900,
            }
            sig_qa = inspect.signature(self.runner.invoke_json)
            if qa_abs_images and "image_paths" in sig_qa.parameters:
                qa_invoke_kw["image_paths"] = qa_abs_images
            if qa_rel_images and "image_rels" in sig_qa.parameters:
                qa_invoke_kw["image_rels"] = qa_rel_images
            qa_res, meta = await self.runner.invoke_json(**qa_invoke_kw)
            acc_usage = _merge_usage(acc_usage, meta.get("usage"))
            qa_llm_calls += int(meta.get("llm_calls") or 1)
        elapsed = round(time.monotonic() - started, 1)

        # Synthesize concrete Bug Tickets from any real Adversarial, BrowserEnv, or Visual/UX failures
        combined_bugs: list[QABugItem] = list(qa_res.bugs)
        existing_titles = {b.title.lower() for b in combined_bugs}
        next_bug_idx = len(combined_bugs) + 1

        visual_score = qa_res.visual_ux_score
        visual_notes = (qa_res.visual_ux_notes or "").strip()
        visual_ok = True
        visual_capped = False
        visual_fail_count = prev_visual_fails
        if visual_score is not None:
            self.store.add_event(
                project_id,
                "QA",
                "qa.visual_ux_reviewed",
                f"Visual & UX Critique Gate: {visual_score}/10 — {visual_notes[:180] or ('Đạt chuẩn' if visual_score >= 6 else 'Chưa đạt chuẩn thẩm mỹ/UX')}",
                {"job_id": job["id"], "visual_ux_score": visual_score, "screenshots_attached": len(qa_abs_images)},
            )
            if visual_score < 6:
                if prev_visual_fails < MAX_VISUAL_POLISH_CYCLES:
                    visual_ok = False
                    visual_fail_count = prev_visual_fails + 1
                    if not any(b.severity in ("critical", "high") for b in combined_bugs):
                        combined_bugs.append(
                            QABugItem(
                                id=f"BUG-{next_bug_idx:02d}",
                                severity="high",
                                title=f"Chất lượng giao diện & trải nghiệm (Visual/UX) chưa đạt chuẩn ({visual_score}/10)",
                                repro_steps="Mở màn hình chính ứng dụng trên trình duyệt/mobile và đối chiếu ảnh chụp `.qa_evidence/`",
                                expected="Visual/UX >= 6/10: đồ họa nhiều lớp chỉn chu, bố cục cân đối, dữ liệu tự nhiên, đầy đủ điều khiển & phản hồi",
                                actual=visual_notes or "Giao diện sơ sài, bố cục mất cân đối hoặc trải nghiệm chưa đạt chuẩn.",
                                affected_files=[],
                            )
                        )
                        next_bug_idx += 1
                else:
                    # Rule 3 (Max 1 Visual Polish Cycle): Stop AI aesthetic loops and hand final call to Human UAT!
                    visual_capped = True
                    visual_ok = True
                    self.store.add_event(
                        project_id,
                        "QA",
                        "qa.visual_cap_handed_to_human",
                        f"Đạt trần {MAX_VISUAL_POLISH_CYCLES} vòng chỉnh Visual/UX ({visual_score}/10) — dừng AI tranh luận, bàn giao Con người chấm tại Cổng #3!",
                        {"job_id": job["id"], "visual_ux_score": visual_score, "visual_fail_count": visual_fail_count},
                    )

        human_uat_checklist = build_human_uat_checklist(
            req_data,
            is_flutter=is_flutter,
            visual_capped=visual_capped,
            visual_notes=visual_notes,
        )

        if not adversarial_run.get("skipped") and not adversarial_run.get("ok"):
            if not any("phản biện" in t or "adversarial" in t for t in existing_titles):
                combined_bugs.append(
                    QABugItem(
                        id=f"BUG-{next_bug_idx:02d}",
                        severity="critical",
                        title="Bộ test phản biện độc lập QA Cấp 2 thất bại",
                        repro_steps="pytest -v tests_qa_adversarial/test_adversarial_qa.py",
                        expected="Toàn bộ test phản biện độc lập PASS",
                        actual=str(adversarial_run.get("logs") or "")[-800:],
                        affected_files=[],
                    )
                )
                next_bug_idx += 1

        for br_issue in browser_qa_run.get("issues") or []:
            sev = str(br_issue.get("severity") or "high")
            if sev not in ("critical", "high", "medium", "low"):
                sev = "high"
            title = str(br_issue.get("title") or "Lỗi trình duyệt Playwright")
            if title.lower() in existing_titles:
                continue
            existing_titles.add(title.lower())
            combined_bugs.append(
                QABugItem(
                    id=f"BUG-{next_bug_idx:02d}",
                    severity=sev,  # type: ignore[arg-type]
                    title=title,
                    repro_steps=f"Mở {br_issue.get('route', '/')} trong Playwright Chromium headless",
                    expected="HTTP 200, có đầy đủ giao diện/form thật, 0 lỗi JS console, không tràn/đè layout",
                    actual=str(br_issue.get("detail") or ""),
                    affected_files=[],
                )
            )
            next_bug_idx += 1

        adv_ok = bool(adversarial_run.get("skipped") or adversarial_run.get("ok"))
        browser_ok = bool(browser_qa_run.get("skipped") or browser_qa_run.get("ok"))
        has_blocking_bug = any(b.severity in ("critical", "high") for b in combined_bugs)
        qa_pass_flag = True if visual_capped else bool(qa_res.passed)
        convergence = evaluate_qa_convergence(
            req_data,
            qa_res.model_dump(mode="json"),
            sandbox_ok=bool(sandbox_res["ok"]),
            adversarial_ok=bool(adv_ok),
            browser_ok=bool(browser_ok),
            visual_ok=bool(visual_ok),
            bug_list=[b.model_dump(mode="json") for b in combined_bugs],
        )
        effective_passed = bool(
            qa_pass_flag
            and sandbox_res["ok"]
            and adv_ok
            and browser_ok
            and visual_ok
            and not has_blocking_bug
            and convergence["converged"]
        )
        self.store.add_event(
            project_id,
            "QA",
            "spec_kit.converge",
            f"Spec-Kit Convergence Gate: {convergence['verdict']} ({convergence['fr_passed']}/{convergence['fr_total']} FR đạt)",
            {"job_id": job["id"], **convergence},
        )

        if not self.store.verify_job_lease(job["id"], job.get("lease_token")):
            return

        creator = f"QA ({meta['connection_name']} · {meta['model']} · {elapsed}s)"
        saved_test = self.store.save_artifact(
            project_id,
            kind="test_result",
            title="Test Result · QA Màn hình (Chức năng & Phi chức năng)",
            stage_label="Giai đoạn 4",
            owner_role="QA",
            status="in_review",
            data={
                "passed": effective_passed,
                "summary": qa_res.summary,
                "input_hash": qa_input_hash,
                "visual_ux_score": visual_score,
                "visual_ux_notes": visual_notes,
                "visual_fail_count": visual_fail_count,
                "visual_capped": visual_capped,
                "human_uat_checklist": human_uat_checklist,
                "sandbox_run": sandbox_res,
                "adversarial_run": adversarial_run,
                "browser_qa": browser_qa_run,
                "commands": qa_cmds,
                "fr_checks": [c.model_dump(mode="json") for c in qa_res.fr_checks],
                "convergence": convergence,
                "recommendations": qa_res.recommendations,
                "bug_count": len(combined_bugs),
            },
            diagrams=[],
            validation={
                "valid": effective_passed,
                "sandbox_ok": sandbox_res["ok"],
                "adversarial_ok": adv_ok,
                "browser_ok": browser_ok,
                "visual_ok": visual_ok,
                "visual_ux_score": visual_score,
                "convergence_verdict": convergence["verdict"],
                "fr_passed": convergence["fr_passed"],
                "fr_total": convergence["fr_total"],
                "bug_count": len(combined_bugs),
                "screenshots": len(browser_qa_run.get("screenshots") or []),
            },
            created_by=creator,
        )

        actions = [
            f"{meta['connection_name']} · {meta['model']} · {elapsed}s",
            f"qa.sandbox={'PASS' if sandbox_res['ok'] else 'FAIL'}",
            f"qa.adversarial={'SKIP' if adversarial_run.get('skipped') else ('PASS' if adv_ok else 'FAIL')}",
            f"qa.browser={'SKIP' if browser_qa_run.get('skipped') else ('PASS' if browser_ok else 'FAIL')}",
            f"spec_kit.converge={convergence['verdict']}({convergence['fr_passed']}/{convergence['fr_total']})",
            *( [f"qa.visual_ux={visual_score}/10"] if visual_score is not None else [] ),
            f"artifact.created(test_result@v{saved_test['version']})",
        ]

        if combined_bugs or not effective_passed:
            bugs_data = [b.model_dump(mode="json") for b in combined_bugs]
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
            if bugs_data:
                saved_bugs = self.store.save_artifact(
                    project_id,
                    kind="bug_ticket",
                    title="Bug Ticket · Phiếu lỗi",
                    stage_label="Giai đoạn 4",
                    owner_role="QA",
                    status="in_review",
                    data={
                        "bugs": bugs_data,
                        "qa_summary": qa_res.summary,
                        "sandbox_logs": sandbox_res["logs"][-4000:],
                        "adversarial_logs": str(adversarial_run.get("logs") or "")[-3000:],
                        "browser_issues": browser_qa_run.get("issues") or [],
                    },
                    diagrams=[],
                    validation={"open_bugs": len(bugs_data)},
                    created_by=creator,
                )
                actions.append(f"artifact.created(bug_ticket@v{saved_bugs['version']})")

        self.store.update_project(project_id, stage=max(4, proj["stage"]))
        mode = proj.get("oversight_mode", "steer")
        max_qa_cycles = max(0, min(2, int(policy.get("max_qa_bugfix_cycles", 1))))
        prior_bugfix_jobs = [j for j in self.store.list_jobs(project_id) if str(j.get("task_id") or "").startswith("BUGFIX-")]
        cycle_keys: set[str] = set()
        for bfj in prior_bugfix_jobs:
            bfp = bfj.get("payload_json") or {}
            if bfp.get("bugfix_cycle") is not None:
                cycle_keys.add(f"c:{bfp['bugfix_cycle']}")
            else:
                created_raw = str(bfj.get("created_at") or "")
                bucket = ""
                if created_raw:
                    try:
                        from datetime import datetime
                        dt = datetime.fromisoformat(created_raw.replace("Z", "+00:00"))
                        bucket = f"t:{int(dt.timestamp() // 15)}"
                    except ValueError:
                        bucket = f"s:{created_raw[:19]}"
                cycle_keys.add(bucket or f"id:{bfj.get('id')}")
        prior_bugfixes = len(cycle_keys)

        gate3_note = ""
        if effective_passed and mode in ("semi_auto", "autonomous"):
            self.store.approve_artifact(project_id, "test_result", auto_mode=mode)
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
            gate3_note = f"Chế độ **`{mode}`**: QA PASS (Coding + Phản biện + BrowserEnv) → **Tự động duyệt Cổng #3** và chuyển ngay sang phòng **Deploy** bật bản chạy thử Docker!"
        elif not effective_passed and mode == "autonomous" and prior_bugfixes < max_qa_cycles and not self.store.has_active_job(project_id, "Coding"):
            qa_logs_blob = (sandbox_res["logs"][-2000:] + "\n" + str(adversarial_run.get("logs") or "")[-2000:]).strip()
            bf_jobs = self.enqueue_owner_routed_bugfixes(
                project_id,
                bugs=[b.model_dump(mode="json") for b in combined_bugs],
                qa_logs=qa_logs_blob,
                task_prefix="BUGFIX",
                title_prefix=f"Tự động sửa lỗi từ QA Cấp 2 (vòng {prior_bugfixes + 1}/{max_qa_cycles})",
            )
            for bfj in bf_jobs:
                actions.append(f"auto_bugfix({bfj['task_id']})")
            bf_summary = ", ".join(
                f"`{bfj['task_id']}` (`{(bfj.get('payload_json') or {}).get('seat', 'dev_1')}`)" for bfj in bf_jobs
            )
            gate3_note = (
                f"Chế độ **`autonomous`**: Phát hiện {len(combined_bugs)} lỗi QA → **Tự động định tuyến về đúng chính chủ module sửa Bug "
                f"({bf_summary}, vòng {prior_bugfixes + 1}/{max_qa_cycles})** rồi kiểm thử lại."
            )
        else:
            actions.append("gate.opened(GATE-3)")
            gate3_note = (
                "Mời bạn xem chi tiết ở Tab **Hồ sơ & Sơ đồ → Test Result**, rồi bấm **Duyệt QA & Chạy thử trong Docker (Cổng #3)**."
                if effective_passed
                else "Bạn có thể bấm **Giao Coding sửa Bug** ở thẻ bên dưới để tự động vá lỗi và test lại, hoặc vẫn duyệt sang Bàn giao để chạy thử."
            )

        verdict_txt = (
            "✅ **ĐẠT (PASS)**"
            if effective_passed
            else f"⚠️ **CẦN SỬA ({len(combined_bugs)} lỗi · Sandbox {'PASS' if sandbox_res['ok'] else 'FAIL'} · "
            f"QA Cấp 2 {'SKIP' if adversarial_run.get('skipped') else ('PASS' if adv_ok else 'FAIL')} · "
            f"BrowserEnv {'SKIP' if browser_qa_run.get('skipped') else ('PASS' if browser_ok else 'FAIL')})**"
        )
        self.store.add_message(
            project_id,
            sender="pm",
            role="PM",
            content=(
                f"Phòng **QA** ({meta['connection_name']} · `{meta['model']}` · {elapsed}s) đã hoàn tất kiểm thử 3 lớp — Kết quả: {verdict_txt}\n"
                f"{convergence['summary']}\n\n"
                f"{qa_res.summary}\n\n"
                f"{gate3_note}"
            ),
            actions=actions,
        )
        self.store.complete_job(
            job["id"],
            worker_name=meta["connection_name"],
            model_used=meta["model"],
            result={
                "passed": effective_passed,
                "bug_count": len(combined_bugs),
                "sandbox": sandbox_res,
                "adversarial_ok": adv_ok,
                "browser_ok": browser_ok,
                "duration_s": elapsed,
            },
            metrics=_build_metrics(meta, elapsed, usage_override=acc_usage, extra={"llm_calls": qa_llm_calls}),
            lease_token=job.get("lease_token"),
        )
