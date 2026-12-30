"""
Domain: Stage 5 (Deploy Manifest, Local Docker Preview, GitHub CI APK & Local arm64 APK jobs).
Public: DeployStageMixin (_run_deploy_job, _run_ci_build_apk_job, _run_local_build_apk_job)
Depends: core.contracts, core.docker_sandbox, core.github_ci, core.runtime_stacks, core.engine.prompts
CalledBy: core.engine.dispatcher.OrchestrationEngine.process_job
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any

from ..android_qa import check_android_device_status, run_android_device_qa
from ..contracts import DeployResponseEnvelope
from ..deploy_templates import build_deterministic_deploy_envelope
from ..docker_sandbox import deterministic_preview_port
from ..github_ci import run_github_ci_apk_build
from ..llm_runner import RoleLLMRunner
from ..runtime_stacks import get_runtime_stack
from .helpers import _build_metrics
from .prompts import DEPLOY_SYSTEM_PROMPT


class DeployStageMixin:
    async def _run_deploy_job(self, job: dict[str, Any]) -> None:
        started = time.monotonic()
        project_id = job["project_id"]
        proj = self.store.get_project(project_id)
        if not proj:
            self.store.fail_job(job["id"], error="Dự án không tồn tại", block=True)
            return

        adr_art = self.store.get_latest_artifact(project_id, "adr")
        api_art = self.store.get_latest_artifact(project_id, "api_contract")
        repo_snapshot = await asyncio.to_thread(self.workspace_mgr.get_repo_snapshot, project_id, max_total_chars=26000)

        adr_data = (adr_art["data_json"] or {}) if adr_art else {}
        context = {
            "project": {"name": proj["name"], "product_type": proj["product_type"], "description": proj["description"][:1000]},
            "adr_summary": {
                "stack_summary": adr_data.get("stack_summary", ""),
                "architecture_style": adr_data.get("architecture_style", ""),
                "folder_structure": adr_data.get("folder_structure", []),
            },
            "repo_snapshot": repo_snapshot,
        }

        policy = proj.get("policy_json") or {}
        stack_spec = get_runtime_stack(policy.get("runtime_stack"))
        tpl_dep = (
            build_deterministic_deploy_envelope(
                project_name=proj["name"],
                file_tree=repo_snapshot.get("file_tree") or [],
                stack_id=stack_spec.id,
            )
            if type(self.runner) is RoleLLMRunner
            else None
        )
        if tpl_dep is not None:
            dep_res = tpl_dep
            meta = {"connection_name": "Deterministic Template", "provider": "builtin", "model": "0-token-deploy", "usage": {}, "llm_calls": 0}
            self._emit_progress(project_id, job, f"1/3 Dùng mẫu đóng gói chuẩn 0-token ({stack_spec.id}) — bỏ qua gọi LLM thừa…")
        else:
            self._emit_progress(project_id, job, "1/3 Đang gọi AI Deploy tạo Dockerfile, compose.yaml và lệnh khởi chạy local…")
            dep_res, meta = await self.runner.invoke_json(
                role="Deploy",
                system_prompt=DEPLOY_SYSTEM_PROMPT,
                user_prompt=json.dumps(context, ensure_ascii=False, indent=2),
                output_type=DeployResponseEnvelope,
                timeout_seconds=600,
            )
        self._emit_progress(project_id, job, f"2/3 Đang commit hồ sơ đóng gói & khởi chạy container Docker Preview (`{dep_res.start_command}`)…")

        repo_dir_dep = self.workspace_mgr.project_dir(project_id)
        existing_dockerfile = ""
        df_path = repo_dir_dep / "Dockerfile"
        if df_path.is_file():
            try:
                cand_df = df_path.read_text(encoding="utf-8", errors="replace")
                if len(cand_df.strip()) >= 40 and "from " in cand_df.lower():
                    existing_dockerfile = cand_df
            except OSError:
                existing_dockerfile = ""
        existing_compose = ""
        for cname in ("compose.yaml", "docker-compose.yml", "docker-compose.yaml"):
            cp_path = repo_dir_dep / cname
            if cp_path.is_file():
                try:
                    cand_cp = cp_path.read_text(encoding="utf-8", errors="replace")
                    if len(cand_cp.strip()) >= 20 and "services:" in cand_cp:
                        existing_compose = cand_cp
                        break
                except OSError:
                    pass

        effective_dockerfile = existing_dockerfile or dep_res.dockerfile
        effective_compose = existing_compose or dep_res.compose_yaml

        # Commit Dockerfile/compose.yaml ONLY when missing/invalid so tested Coding Docker configs (e.g. VOLUME /data) are preserved!
        files_to_commit: list[dict[str, str]] = [
            {
                "path": "README_RUN.md",
                "content": (
                    f"# Hướng dẫn chạy {proj['name']}\n\n"
                    f"- Runtime: {dep_res.stack_runtime}\n"
                    f"- Lệnh khởi chạy trong Docker Sandbox: `{dep_res.start_command}`\n\n"
                    + "\n".join(f"- {step}" for step in dep_res.run_instructions)
                ),
            },
        ]
        if not existing_dockerfile:
            files_to_commit.append({"path": "Dockerfile", "content": dep_res.dockerfile})
        if not existing_compose:
            files_to_commit.append({"path": "compose.yaml", "content": dep_res.compose_yaml})
        if dep_res.env_example.strip() and not (repo_dir_dep / ".env.example").is_file():
            files_to_commit.append({"path": ".env.example", "content": dep_res.env_example})
        for ef in dep_res.extra_files:
            ef_data = ef.model_dump(mode="json")
            if ef_data.get("path") and not (repo_dir_dep / ef_data["path"]).is_file():
                files_to_commit.append(ef_data)

        if not self.store.verify_job_lease(job["id"], job.get("lease_token")):
            return

        async with self._git_lock(project_id):
            committed = await asyncio.to_thread(
                self.workspace_mgr.commit_direct,
                project_id,
                files_to_commit,
                "chore(deploy): add Dockerfile, compose.yaml, and local preview config",
            )

        preview_port = deterministic_preview_port(project_id)
        preview_info: dict[str, Any] = {
            "running": False,
            "status": "not_started",
            "port": preview_port,
            "url": f"http://127.0.0.1:{preview_port}",
            "logs": "",
        }
        is_flutter = bool(stack_spec.supports_flutter or "pubspec.yaml" in (repo_snapshot.get("file_tree") or []))
        flutter_build_res: dict[str, Any] | None = None
        eff_start_cmd = dep_res.start_command
        apk_async_mode = ""
        if is_flutter:
            eff_start_cmd = "python3 -m http.server 8000 --bind 0.0.0.0 -d build/web"
            if self.sandbox.enabled:
                if hasattr(self.sandbox, "build_flutter_web"):
                    self._emit_progress(
                        project_id,
                        job,
                        "2.5/3 Đang biên dịch nhanh Flutter Web Preview (`build/web`) để mở chạy thử ngay…",
                    )
                    try:
                        flutter_build_res = await asyncio.to_thread(
                            self.sandbox.build_flutter_web,
                            project_id=project_id,
                            allow_network=(policy.get("network_install") == "allow"),
                            timeout_seconds=600,
                        )
                    except Exception as fb_exc:
                        flutter_build_res = {"ok": False, "exit_code": 1, "logs": str(fb_exc), "duration_s": 0.0}
                    # Decide async APK build backend (GitHub CI cloud offload vs Local Sandbox arm64)
                    gh_pub = self.github_ci_store.get_public_config() if self.github_ci_store else {}
                    if gh_pub.get("configured") and gh_pub.get("auto_on_deploy", True):
                        apk_async_mode = "github_ci"
                    else:
                        apk_async_mode = "local_sandbox"
                elif hasattr(self.sandbox, "build_flutter_outputs"):
                    self._emit_progress(
                        project_id,
                        job,
                        "2.5/3 Đang biên dịch Flutter Web Preview & Android APK trong Sandbox Flutter…",
                    )
                    try:
                        flutter_build_res = await asyncio.to_thread(
                            self.sandbox.build_flutter_outputs,
                            project_id=project_id,
                            allow_network=(policy.get("network_install") == "allow"),
                            timeout_seconds=1200,
                        )
                    except Exception as fb_exc:
                        flutter_build_res = {"ok": False, "exit_code": 1, "logs": str(fb_exc), "duration_s": 0.0}

        if not is_flutter and policy.get("network_install") == "allow" and self.sandbox.enabled and hasattr(self.sandbox, "run_install"):
            try:
                ws_dir_dep = self.workspace_mgr.project_dir(project_id)
                safe_pid_dep = re.sub(r"[^A-Za-z0-9._-]", "_", project_id)
                dep_cmds: list[str] = []
                if (ws_dir_dep / "requirements.txt").is_file() and not (ws_dir_dep / ".py_deps").is_dir():
                    dep_cmds.append(
                        f"mkdir -p /workspaces/{safe_pid_dep}/.py_deps && pip install --no-cache-dir --upgrade --target /workspaces/{safe_pid_dep}/.py_deps -r requirements.txt"
                    )
                if (ws_dir_dep / "package.json").is_file() and not (ws_dir_dep / "node_modules").is_dir():
                    dep_cmds.append("npm install --no-audit --no-fund")
                if dep_cmds:
                    self._emit_progress(project_id, job, "2.6/3 Đang cài gói phụ thuộc (Pha 1 có mạng) trước khi mở Local Preview…")
                    await asyncio.to_thread(
                        self.sandbox.run_install,
                        project_id=project_id,
                        workdir_rel=safe_pid_dep,
                        commands=dep_cmds,
                        timeout_seconds=300,
                        image=stack_spec.sandbox_image,
                    )
            except Exception:
                pass

        if self.sandbox.enabled:
            try:
                preview_info = await asyncio.to_thread(
                    self.sandbox.start_preview,
                    project_id=project_id,
                    start_command=eff_start_cmd,
                    port=preview_port,
                    image=stack_spec.sandbox_image,
                )
            except Exception as prev_exc:
                preview_info["status"] = "start_failed"
                preview_info["logs"] = str(prev_exc)

        flutter_ok = (flutter_build_res is None) or bool(flutter_build_res.get("ok"))
        preview_ok = (not self.sandbox.enabled) or bool(preview_info.get("running"))
        deploy_ok = bool(preview_ok and flutter_ok)

        apk_info = await asyncio.to_thread(self.workspace_mgr.get_apk_info, project_id)
        elapsed = round(time.monotonic() - started, 1)
        creator = f"Deploy ({meta['connection_name']} · {meta['model']} · {elapsed}s)"
        saved_dep = self.store.save_artifact(
            project_id,
            kind="deployment_manifest",
            title="Deployment Manifest",
            stage_label="Giai đoạn 5",
            owner_role="Deploy",
            status="approved" if deploy_ok else "in_review",
            data={
                "summary": dep_res.summary,
                "stack_runtime": dep_res.stack_runtime,
                "runtime_stack": stack_spec.id,
                "start_command": eff_start_cmd,
                "health_path": dep_res.health_path,
                "container_port": 8000,
                "dockerfile": effective_dockerfile,
                "compose_yaml": effective_compose,
                "preserved_existing_dockerfile": bool(existing_dockerfile),
                "preserved_existing_compose": bool(existing_compose),
                "env_example": dep_res.env_example,
                "run_instructions": dep_res.run_instructions,
                "commit_sha": committed["commit_sha"],
                "preview": preview_info,
                "apk": apk_info,
                "flutter_build": flutter_build_res,
            },
            diagrams=[],
            validation={
                "valid": deploy_ok,
                "preview_running": bool(preview_info.get("running")),
                "flutter_ok": flutter_ok,
                "apk_available": bool(apk_info.get("available")),
            },
            created_by=creator,
        )

        # Auto-dispatch non-blocking APK build job in background so Web Preview is playable IMMEDIATELY!
        apk_job_code = ""
        if is_flutter and apk_async_mode and not self.store.has_active_job(project_id, "Deploy", exclude_job_id=job["id"]):
            if apk_async_mode == "github_ci":
                apk_job = self.store.enqueue_job(
                    project_id,
                    role="Deploy",
                    task_id=f"CI-APK-{saved_dep['version']:02d}",
                    title="Build Android Release APK trên GitHub Actions CI (~20 MB)",
                    payload={"kind": "ci_build_apk"},
                    wave=6,
                    max_attempts=1,
                )
                apk_job_code = apk_job["task_id"]
                self.notify()
            elif apk_async_mode == "local_sandbox" and hasattr(self.sandbox, "build_flutter_outputs"):
                apk_job = self.store.enqueue_job(
                    project_id,
                    role="Deploy",
                    task_id=f"LOCAL-APK-{saved_dep['version']:02d}",
                    title="Đóng gói Android arm64 APK chạy nền (Docker Sandbox)",
                    payload={"kind": "local_build_apk"},
                    wave=6,
                    max_attempts=1,
                )
                apk_job_code = apk_job["task_id"]
                self.notify()

        self.store.update_project(project_id, stage=5)
        preview_url = preview_info.get("url", f"http://127.0.0.1:{preview_port}")
        status_line = (
            f"🚀 **Ứng dụng đang chạy cô lập trong Docker tại: `{preview_url}`** (mở thẳng trình duyệt để test!)."
            if preview_info.get("running")
            else f"⚠️ Container chạy thử chưa lên trạng thái running (`{preview_info.get('status')}`). Bạn xem log và bấm **Khởi động lại Preview** ở Tab **Hồ sơ → Deployment Manifest**."
        )
        if apk_info.get("available"):
            apk_line = f"\n📱 **Đã đóng gói xong Android APK (`{apk_info['filename']}` · {apk_info['size_mb']} MB)**: tải trực tiếp tại Tab **Hồ sơ → Deployment Manifest → Tải file Android (.apk)** để cài lên điện thoại!"
        elif apk_job_code and apk_async_mode == "github_ci":
            apk_line = f"\n☁️ **Đang tự động build Android Release APK (~20 MB) trên GitHub Actions CI (`{apk_job_code}`)** — không tốn CPU/RAM máy bạn! Bạn cứ mở Web Preview test trước, xong hệ thống sẽ tự tải `.apk` về."
        elif apk_job_code:
            apk_line = f"\n📱 **Đang đóng gói Android arm64 APK chạy nền (`{apk_job_code}`)** — bạn cứ mở Web Preview test trước, xong nút **Tải `.apk`** sẽ tự sáng lên!"
        else:
            apk_line = ""
        self.store.add_message(
            project_id,
            sender="pm",
            role="PM",
            content=(
                f"Phòng **Deploy** ({meta['connection_name']} · `{meta['model']}` · {elapsed}s) đã hoàn tất đóng gói **Giai đoạn 5 (Bàn giao)**!\n\n"
                f"{dep_res.summary}\n\n"
                f"{status_line}{apk_line}\n"
                f"- Lệnh chạy: `{eff_start_cmd}` · Commit `{committed['commit_sha']}`"
            ),
            actions=[
                f"{meta['connection_name']} · {meta['model']} · {elapsed}s",
                f"artifact.created(deployment_manifest@v{saved_dep['version']})",
                f"preview.{'running' if preview_info.get('running') else 'stopped'}({preview_port})",
            ]
            + ([f"apk.built({apk_info['size_mb']}MB)"] if apk_info.get("available") else [])
            + ([f"apk.queued({apk_job_code})"] if apk_job_code else []),
        )
        self.store.complete_job(
            job["id"],
            worker_name=meta["connection_name"],
            model_used=meta["model"],
            result={
                "deployment_version": saved_dep["version"],
                "preview": preview_info,
                "apk": apk_info,
                "apk_job": apk_job_code,
                "duration_s": elapsed,
            },
            metrics=_build_metrics(meta, elapsed),
            lease_token=job.get("lease_token"),
        )

    def _update_latest_manifest_apk(
        self,
        project_id: str,
        *,
        apk_info: dict[str, Any],
        build_res: dict[str, Any],
        build_key: str,
    ) -> None:
        dep_art = self.store.get_latest_artifact(project_id, "deployment_manifest")
        if not dep_art:
            return
        data = dict(dep_art.get("data_json") or {})
        data["apk"] = apk_info
        data[build_key] = build_res
        val = dict(dep_art.get("validation_json") or {})
        val["apk_available"] = bool(apk_info.get("available"))
        self.store.save_artifact(
            project_id,
            kind="deployment_manifest",
            title=dep_art.get("title") or "Deployment Manifest",
            stage_label=dep_art.get("stage_label") or "Giai đoạn 5",
            owner_role="Deploy",
            status=dep_art.get("status") or "approved",
            data=data,
            diagrams=dep_art.get("diagrams_json") or [],
            validation=val,
            created_by=f"Deploy ({'GitHub Actions CI' if build_key == 'ci_build' else 'Local Sandbox APK'})",
        )

    async def _run_ci_build_apk_job(self, job: dict[str, Any]) -> None:
        started = time.monotonic()
        project_id = job["project_id"]
        proj = self.store.get_project(project_id)
        if not proj:
            self.store.fail_job(job["id"], error="Dự án không tồn tại", block=True)
            return
        if not self.github_ci_store:
            self.store.fail_job(job["id"], error="GitHub CI Builder chưa được khởi tạo.", block=True)
            return
        cfg = self.github_ci_store.get_secret_config()
        if not cfg.get("token") or not cfg.get("repo"):
            self.store.fail_job(
                job["id"],
                error="Chưa cấu hình GitHub PAT ở Worker Manager (:8060 → GitHub Actions Build Farm).",
                block=True,
            )
            return
        payload = job.get("payload_json") or {}
        build_mode = payload.get("build_mode") or cfg.get("build_mode") or "release"
        ws_dir = self.workspace_mgr.project_dir(project_id)
        build_seq = max(
            1,
            sum(1 for j in self.store.list_jobs(project_id) if str(j.get("task_id", "")).startswith("CI-APK")),
        )

        def _on_prog(msg: str, extra: dict[str, Any]) -> None:
            detail = f"Run URL: {extra['run_url']}" if extra.get("run_url") else ""
            self._emit_progress(project_id, job, msg, detail)

        res = await asyncio.to_thread(
            run_github_ci_apk_build,
            workspace_dir=ws_dir,
            project_id=project_id,
            project_name=proj["name"],
            repo=cfg["repo"],
            token=cfg["token"],
            build_mode=build_mode,
            build_seq=build_seq,
            timeout_seconds=720,
            on_progress=_on_prog,
        )
        apk_info = await asyncio.to_thread(self.workspace_mgr.get_apk_info, project_id)
        self._update_latest_manifest_apk(project_id, apk_info=apk_info, build_res=res, build_key="ci_build")
        elapsed = round(time.monotonic() - started, 1)

        if not res.get("ok"):
            raise RuntimeError(res.get("logs") or "GitHub Actions build APK thất bại.")

        # Optional automatic Android Emulator / ADB Device QA if an emulator/device is online
        android_qa_res: dict[str, Any] | None = None
        if apk_info.get("available"):
            try:
                adb_st = await asyncio.to_thread(check_android_device_status)
                if adb_st.get("available") and adb_st.get("booted"):
                    self._emit_progress(
                        project_id,
                        job,
                        f"5/5 Đang tự động chạy Android Device QA trên `{adb_st.get('model')}` (`{adb_st.get('target')}`)…",
                    )
                    apk_path = ws_dir / ".artifacts" / str(apk_info["filename"])
                    apk_meta_path = ws_dir / ".artifacts" / "apk_meta.json"
                    ev_dir = ws_dir / ".qa_evidence"
                    android_qa_res = await asyncio.to_thread(
                        run_android_device_qa,
                        apk_path,
                        ev_dir,
                        apk_meta_path=apk_meta_path,
                    )
                    dep = self.store.get_latest_artifact(project_id, "deployment_manifest")
                    if dep:
                        ddata = dict(dep.get("data_json") or {})
                        ddata["android_qa"] = android_qa_res
                        dval = dict(dep.get("validation_json") or {})
                        dval["android_qa_ok"] = bool(android_qa_res.get("passed"))
                        self.store.save_artifact(
                            project_id,
                            kind="deployment_manifest",
                            title=dep.get("title") or "Deployment Manifest · Bàn giao & Chạy thử",
                            stage_label=dep.get("stage_label") or "Giai đoạn 5",
                            owner_role=dep.get("owner_role") or "Deploy",
                            status=dep.get("status") or "approved",
                            data=ddata,
                            diagrams=dep.get("diagrams_json") or [],
                            validation=dval,
                            created_by="Deploy (GitHub Actions CI + Android QA)",
                        )
            except Exception:
                android_qa_res = None

        if not self.store.verify_job_lease(job["id"], job.get("lease_token")):
            return
        app_id_txt = f" · `{res['application_id']}`" if res.get("application_id") else ""
        qa_line = ""
        if android_qa_res:
            qa_icon = "✅" if android_qa_res.get("passed") else "⚠️"
            qa_line = f"\n- {qa_icon} **Android Device QA:** {android_qa_res.get('summary')}"
        self.store.add_message(
            project_id,
            sender="pm",
            role="PM",
            content=(
                f"☁️ **GitHub Actions CI** (`{res.get('repo')}`) đã build xong Android APK (**`{apk_info['filename']}` · {apk_info['size_mb']} MB{app_id_txt}**) trong **{elapsed}s**!\n\n"
                f"- Bản **v{build_seq}** cài song song độc lập trên cùng điện thoại (không ghi đè bản cũ).{qa_line}\n"
                f"- Tải trực tiếp (hoặc quét mã QR cài lên điện thoại) tại Tab **Hồ sơ → Deployment Manifest**.\n"
                f"- Link GitHub Run: {res.get('run_url') or '—'}"
            ),
            actions=[f"github_ci.apk(v{build_seq} · {apk_info['size_mb']}MB · {elapsed}s)"],
        )
        self.store.complete_job(
            job["id"],
            worker_name="GitHub Actions CI",
            model_used=cfg["repo"],
            result={"ci_build": res, "apk": apk_info, "android_qa": android_qa_res, "duration_s": elapsed},
            metrics={"duration_s": elapsed, "source": "github_ci"},
            lease_token=job.get("lease_token"),
        )

    async def _run_local_build_apk_job(self, job: dict[str, Any]) -> None:
        started = time.monotonic()
        project_id = job["project_id"]
        proj = self.store.get_project(project_id)
        if not proj:
            self.store.fail_job(job["id"], error="Dự án không tồn tại", block=True)
            return
        policy = proj.get("policy_json") or {}
        self._emit_progress(project_id, job, "1/2 Đang biên dịch Android arm64 APK cục bộ trong `sandbox-flutter`…")
        res = await asyncio.to_thread(
            self.sandbox.build_flutter_outputs,
            project_id=project_id,
            allow_network=(policy.get("network_install") == "allow"),
            include_web=False,
            timeout_seconds=1200,
        )
        apk_info = await asyncio.to_thread(self.workspace_mgr.get_apk_info, project_id)
        self._update_latest_manifest_apk(project_id, apk_info=apk_info, build_res=res, build_key="flutter_build")
        elapsed = round(time.monotonic() - started, 1)
        if not res.get("ok"):
            raise RuntimeError(f"Local Sandbox build APK thất bại (exit {res.get('exit_code')}):\n{(res.get('logs') or '')[-1500:]}")
        if not self.store.verify_job_lease(job["id"], job.get("lease_token")):
            return
        self.store.add_message(
            project_id,
            sender="pm",
            role="PM",
            content=(
                f"📱 **Local Sandbox Flutter** đã đóng gói xong Android arm64 APK (**`{apk_info['filename']}` · {apk_info['size_mb']} MB**) trong **{elapsed}s**!\n"
                f"- Tải trực tiếp tại Tab **Hồ sơ → Deployment Manifest → Tải file Android (.apk)**."
            ),
            actions=[f"local.apk({apk_info['size_mb']}MB · {elapsed}s)"],
        )
        self.store.complete_job(
            job["id"],
            worker_name="Docker Sandbox Flutter",
            model_used="android-arm64",
            result={"flutter_build": res, "apk": apk_info, "duration_s": elapsed},
            metrics={"duration_s": elapsed, "source": "local_sandbox"},
            lease_token=job.get("lease_token"),
        )
