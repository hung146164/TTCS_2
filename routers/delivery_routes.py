"""
Domain: Workspace REST routes for Docker Local Preview, Flutter APK/GitHub CI, QA Evidence, ZIP & SSE.
Public: register_delivery_routes
Depends: core.db, core.engine, core.runtime_stacks
CalledBy: routers.workspace.create_workspace_router
"""
from __future__ import annotations

import asyncio
import json
import re
import unicodedata
from pathlib import Path
from typing import Any, Callable

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response, StreamingResponse

from core.android_qa import check_android_device_status, run_android_device_qa, select_compatible_apk
from core.db import CoreStore
from core.engine import OrchestrationEngine
from core.runtime_stacks import get_runtime_stack
from core.spec_kit import (
    list_bugfix_reports,
    render_constitution,
    resolve_preset,
    sanitize_bug_slug,
    sync_workspace_constitution,
)


def _ascii_slug(value: str, fallback: str = "app") -> str:
    text = (value or "").replace("đ", "d").replace("Đ", "D")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", text.lower()).strip("-_")
    return slug or fallback


def register_delivery_routes(
    router: APIRouter,
    store: CoreStore,
    engine: OrchestrationEngine,
    require_project: Callable[[str], dict[str, Any]],
) -> None:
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
        slug = _ascii_slug(proj["name"], "app")
        mode_tag = _ascii_slug(apk.get("build_mode") or ("release" if "release" in apk.get("filename", "") else "debug"), "release")
        built_tag = "".join(ch for ch in str(apk.get("built_at") or "") if ch.isdigit())[-6:]
        dl_name = f"{slug}-{mode_tag}-{built_tag}.apk" if built_tag else f"{slug}-{mode_tag}.apk"
        return Response(
            content=apk_path.read_bytes(),
            media_type="application/vnd.android.package-archive",
            headers={
                "Content-Disposition": f'attachment; filename="{dl_name}"',
                "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            },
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

    @router.get("/projects/{project_id}/spec-kit")
    def get_project_spec_kit(project_id: str, sync_file: bool = False):
        proj = require_project(project_id)
        policy = proj.get("policy_json") or {}
        stack_spec = get_runtime_stack(policy.get("runtime_stack"))
        hint_txt = f"{proj.get('name', '')} {proj.get('description', '')}"
        preset = resolve_preset(
            stack_spec.id,
            proj.get("product_type", ""),
            explicit_preset=policy.get("spec_kit_preset"),
            hint_text=hint_txt,
        )
        ws_dir = engine.workspace_mgr.root / engine.workspace_mgr._safe_id(project_id) if hasattr(engine.workspace_mgr, "_safe_id") else None
        if ws_dir and ws_dir.is_dir() and sync_file:
            sync_workspace_constitution(
                ws_dir,
                stack_id=stack_spec.id,
                product_type=proj.get("product_type", ""),
                project_name=proj.get("name", ""),
                preset=preset,
            )
        constitution = render_constitution(
            stack_spec.id,
            product_type=proj.get("product_type", ""),
            hint_text=hint_txt,
            workspace_dir=ws_dir if (ws_dir and ws_dir.is_dir()) else None,
            preset=preset,
            max_chars=6000,
        )
        spec_art = store.get_latest_artifact(project_id, "spec_analysis")
        qa_art = store.get_latest_artifact(project_id, "test_result")
        qa_conv = ((qa_art or {}).get("data_json") or {}).get("convergence")
        return {
            "project_id": project_id,
            "stack": stack_spec.id,
            "preset": preset,
            "constitution": constitution,
            "spec_analysis": (spec_art or {}).get("data_json"),
            "qa_convergence": qa_conv,
            "bugfix_reports": list_bugfix_reports(ws_dir if (ws_dir and ws_dir.is_dir()) else None),
        }

    @router.post("/projects/{project_id}/bugs/fix")
    async def trigger_standalone_bugfix(project_id: str, request: Request):
        proj = require_project(project_id)
        body: dict[str, Any] = {}
        try:
            parsed = await request.json()
            if isinstance(parsed, dict):
                body = parsed
        except Exception:
            body = {}
        symptom = str(body.get("symptom") or body.get("title") or "").strip()
        if not symptom:
            raise HTTPException(422, "Thiếu mô tả lỗi `symptom` cần sửa.")
        slug = sanitize_bug_slug(str(body.get("slug") or symptom[:40]), fallback="bugfix")
        severity = str(body.get("severity") or "high").strip().lower()
        if severity not in ("critical", "high", "medium", "low"):
            severity = "high"
        repro_steps = str(body.get("repro_steps") or "").strip()
        expected = str(body.get("expected") or "").strip()
        actual = str(body.get("actual") or "").strip()
        affected_files = [str(x).strip() for x in (body.get("affected_files") or []) if str(x).strip()]
        auto_build_apk_ci = bool(body.get("auto_build_apk_ci", False))
        skip_full_qa = bool(body.get("skip_full_qa", auto_build_apk_ci))

        seq = len(store.list_jobs(project_id)) + 1
        bug_item = {
            "id": f"BUG-SDD-{seq:02d}",
            "severity": severity,
            "title": symptom[:220],
            "repro_steps": repro_steps or symptom,
            "expected": expected or "Hành vi hoạt động đúng theo Spec & Hiến pháp Studio, không lỗi runtime.",
            "actual": actual or symptom,
            "affected_files": affected_files,
        }
        job = store.enqueue_job(
            project_id,
            role="Coding",
            task_id=f"BUGFIX-SDD-{seq:02d}",
            title=f"[Spec-Kit Bugfix · {slug}] {symptom[:110]}",
            payload={
                "kind": "fix_bugs",
                "standalone_bugfix": True,
                "bug_slug": slug,
                "bugs": [bug_item],
                "user_instruction": symptom,
                "auto_build_apk_ci": auto_build_apk_ci,
                "skip_full_qa": skip_full_qa,
                "seat": "dev_1",
            },
            wave=5,
            max_attempts=2,
        )
        store.add_event(
            project_id,
            "PM",
            "spec_kit.bugfix_queued",
            f"🩺 Khởi chạy Spec-Kit Standalone Bugfix `{slug}` (`{job['task_id']}` · auto_ci={auto_build_apk_ci})",
            {"job_id": job["id"], "slug": slug, "severity": severity, "auto_build_apk_ci": auto_build_apk_ci},
        )
        engine.notify()
        return {
            "queued": True,
            "slug": slug,
            "job": job,
            "auto_build_apk_ci": auto_build_apk_ci,
            "skip_full_qa": skip_full_qa,
        }

    @router.get("/android-qa/status")
    def android_qa_status(target: str = ""):
        return check_android_device_status(target or None)

    @router.post("/projects/{project_id}/android-qa/run")
    async def run_project_android_qa(project_id: str, request: Request):
        require_project(project_id)
        body: dict[str, Any] = {}
        try:
            raw = await request.body()
            if raw.strip():
                body = json.loads(raw.decode("utf-8"))
        except Exception:
            body = {}
        target = str(body.get("target") or "").strip() or None
        max_taps = max(0, min(4, int(body.get("max_taps", 2) or 2)))

        apk_info = engine.workspace_mgr.get_apk_info(project_id)
        if not apk_info.get("available"):
            raise HTTPException(404, "Dự án chưa có file Android `.apk` nào để kiểm thử. Hãy build APK trước.")

        ws_dir = engine.workspace_mgr.project_dir(project_id)
        artifacts_dir = ws_dir / ".artifacts"
        preferred_apk = artifacts_dir / str(apk_info["filename"])
        dev_st = await asyncio.to_thread(check_android_device_status, target)
        apk_path, apk_meta_path = select_compatible_apk(
            artifacts_dir,
            list(dev_st.get("abis") or []),
            preferred_apk=preferred_apk,
        )
        if not apk_path:
            raise HTTPException(404, "Không tìm thấy tệp `.apk` trong `.artifacts/`.")
        ev_dir = ws_dir / ".qa_evidence"

        res = await asyncio.to_thread(
            run_android_device_qa,
            apk_path,
            ev_dir,
            apk_meta_path=apk_meta_path,
            target=target,
            max_taps=max_taps,
        )

        # Persist result into latest deployment_manifest artifact
        dep = store.get_latest_artifact(project_id, "deployment_manifest")
        if dep:
            data = dict(dep.get("data_json") or {})
            data["android_qa"] = res
            val = dict(dep.get("validation_json") or {})
            val["android_qa_ok"] = bool(res.get("passed"))
            store.save_artifact(
                project_id,
                kind="deployment_manifest",
                title=dep.get("title") or "Deployment Manifest · Bàn giao & Chạy thử",
                stage_label=dep.get("stage_label") or "Giai đoạn 5",
                owner_role=dep.get("owner_role") or "Deploy",
                status=dep.get("status") or "approved",
                data=data,
                diagrams=dep.get("diagrams_json") or [],
                validation=val,
                created_by="QA (Android Device ADB)",
            )

        store.add_event(
            project_id,
            "QA",
            "android_qa.completed",
            str(res.get("summary") or "Hoàn tất Android Device QA"),
            {
                "passed": bool(res.get("passed")),
                "target": res.get("target"),
                "package_name": res.get("package_name"),
                "screenshots": res.get("screenshots") or [],
                "crash_count": len(res.get("crashes") or []),
            },
        )
        return res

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
    def workspace_files(
        project_id: str,
        path: str = "",
        offset: int = 1,
        limit: int = 400,
        mode: str = "content",
        if_mtime: float | None = None,
        prefer_worktree: bool = True,
    ):
        require_project(project_id)
        if path.strip():
            try:
                return engine.workspace_mgr.read_file_preview(
                    project_id,
                    path.strip(),
                    offset=offset,
                    limit=limit,
                    prefer_worktree=prefer_worktree,
                    if_mtime=if_mtime,
                    mode=mode,
                )
            except (FileNotFoundError, ValueError) as exc:
                raise HTTPException(404, str(exc)) from exc
        return {"files": engine.workspace_mgr.list_files(project_id)}

    @router.get("/projects/{project_id}/workspace/download")
    def workspace_download(project_id: str):
        proj = require_project(project_id)
        files = engine.workspace_mgr.list_files(project_id)
        if not files:
            raise HTTPException(404, "Workspace dự án chưa có mã nguồn nào để tải về")
        zip_bytes = engine.workspace_mgr.build_zip_bytes(project_id)
        slug = _ascii_slug(proj["name"], "project")
        return Response(
            content=zip_bytes,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{slug}-source.zip"'},
        )

    @router.get("/projects/{project_id}/handover/download")
    def download_client_handover_pack(project_id: str):
        from core.handover import build_client_handover_zip

        proj = require_project(project_id)
        ws_dir = engine.workspace_mgr.project_dir(project_id)
        zip_bytes, fname = build_client_handover_zip(
            project=proj,
            artifacts=store.list_latest_artifacts(project_id),
            jobs=store.list_jobs(project_id),
            events=store.list_events(project_id, limit=250),
            workspace_dir=ws_dir,
        )
        safe_fname = f"{_ascii_slug(fname[:-4] if fname.lower().endswith('.zip') else fname, 'handover')}.zip"
        store.add_event(
            project_id,
            "User",
            "handover.exported",
            f"Đã xuất Gói Bàn Giao Khách Hàng `{safe_fname}` ({round(len(zip_bytes)/1024, 1)} KB)",
            {"filename": safe_fname, "size_bytes": len(zip_bytes)},
        )
        return Response(
            content=zip_bytes,
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="{safe_fname}"',
                "Cache-Control": "no-store",
            },
        )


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

    @router.get("/lessons")
    def list_company_lessons(
        tag: str = "",
        stack: str = "",
        product_type: str = "",
        limit: int = 50,
    ):
        from core.lessons_ledger import get_ledger_stats, load_lessons, select_lessons_for_context

        data_dir = engine.workspace_mgr.root.parent if hasattr(engine, "workspace_mgr") else None
        if tag or stack or product_type:
            lessons = select_lessons_for_context(
                stack_id=stack or None,
                product_type=product_type,
                tags=[tag] if tag else None,
                data_dir=data_dir,
                max_items=max(1, min(limit, 100)),
            )
        else:
            lessons = load_lessons(data_dir)[: max(1, min(limit, 100))]
        return {
            "lessons": lessons,
            "stats": get_ledger_stats(data_dir),
        }

    @router.post("/lessons")
    async def create_company_lesson(request: Request):
        from core.lessons_ledger import get_ledger_stats, record_lesson

        body: dict[str, Any] = {}
        try:
            body = await request.json()
        except Exception:
            body = {}
        title = str(body.get("title") or "").strip()
        rule = str(body.get("rule") or "").strip()
        if not title or not rule:
            raise HTTPException(status_code=400, detail="Cần điền đủ `title` và `rule` cho bài học kinh nghiệm.")
        data_dir = engine.workspace_mgr.root.parent if hasattr(engine, "workspace_mgr") else Path("data")
        saved = record_lesson(
            data_dir,
            title=title,
            rule=rule,
            symptom=str(body.get("symptom") or ""),
            root_cause=str(body.get("root_cause") or ""),
            tags=body.get("tags") or [],
            gate_id=str(body.get("gate_id") or ""),
            severity=str(body.get("severity") or "medium"),
            source_project=str(body.get("source_project") or ""),
            lesson_id=str(body.get("id") or ""),
        )
        return {"ok": True, "lesson": saved, "stats": get_ledger_stats(data_dir)}

    @router.get("/vault/search")
    def search_studio_vault(
        q: str = "",
        kind: str = "",
        alpha_only: bool = False,
        limit: int = 12,
    ):
        from core.asset_broker import DEFAULT_VAULT_DIR, search_vault

        return search_vault(
            query=q,
            kind=kind,
            require_alpha=alpha_only,
            vault_dir=DEFAULT_VAULT_DIR,
            max_results=limit,
        )

    @router.post("/vault/reindex")
    def reindex_studio_vault():
        from core.asset_broker import DEFAULT_VAULT_DIR, scan_and_index_vault

        catalog = scan_and_index_vault(DEFAULT_VAULT_DIR, unpack_zips=True)
        return {
            "ok": True,
            "total_assets": catalog["total_assets"],
            "counts_by_kind": catalog["counts_by_kind"],
            "unpacked_zips": catalog["unpacked_zips"],
            "updated_at": catalog["updated_at"],
        }

    @router.get("/projects/{project_id}/live-progress")
    def get_project_live_progress(project_id: str):
        """Non-black-box live flight tracker: active job 5-step phase + live worktree modified files + quick build/preview status."""
        import subprocess
        from datetime import datetime, timezone

        proj = require_project(project_id)
        policy = proj.get("policy_json") or {}
        stack_spec = get_runtime_stack(policy.get("runtime_stack"))
        jobs = store.list_jobs(project_id)
        events = store.list_events(project_id, limit=80)
        ws_dir = (
            engine.workspace_mgr.project_dir(project_id)
            if hasattr(engine.workspace_mgr, "project_dir")
            else None
        )

        def _elapsed_sec(iso_str: str | None) -> int:
            if not iso_str:
                return 0
            try:
                dt = datetime.fromisoformat(str(iso_str).replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return max(0, int((datetime.now(timezone.utc) - dt).total_seconds()))
            except Exception:
                return 0

        def _scan_worktree_files(task_id: str) -> list[dict[str, str]]:
            if not ws_dir or not ws_dir.is_dir() or not task_id:
                return []
            wt_root = ws_dir / ".worktrees"
            if not wt_root.is_dir():
                return []
            raw_tid = re.sub(r"^(?:CODE|BUGFIX)-", "", str(task_id).strip(), flags=re.I)
            cand_map: dict[str, Path] = {}
            for pat in (f"{raw_tid}*", f"{task_id}*"):
                if not pat or pat == "*":
                    continue
                for p in wt_root.glob(pat):
                    if p.is_dir():
                        cand_map[str(p)] = p
            matches = sorted(cand_map.values(), key=lambda p: p.stat().st_mtime, reverse=True)
            if not matches:
                return []
            try:
                out = subprocess.check_output(
                    ["git", "-C", str(matches[0]), "status", "--porcelain", "-uall"],
                    text=True,
                    timeout=3,
                    stderr=subprocess.DEVNULL,
                )
                files: list[dict[str, str]] = []
                for line in out.splitlines():
                    if len(line) < 4:
                        continue
                    code = line[:2].strip() or "M"
                    rel = line[3:].strip()
                    if rel and not rel.startswith("."):
                        files.append({"status": code, "path": rel, "name": Path(rel).name})
                return files[:18]
            except Exception:
                return []

        def _build_steps(job: dict[str, Any], mod_files: list[dict[str, str]], job_evs: list[dict[str, Any]]) -> tuple[list[dict[str, str]], str]:
            role = str(job.get("role") or "")
            task_id = str(job.get("task_id") or "")
            status = str(job.get("status") or "pending")
            ev_blob = " ".join(
                f"{e.get('event_type', '')} {e.get('summary', '')} {json.dumps(e.get('payload_json') or {}, ensure_ascii=False)}"
                for e in job_evs
            ).lower()

            if role == "Coding":
                labels = ["Nhận lệnh", "Agentic Code", "17 Gate & Sandbox", "PR Review", "Merge main"]
                if status == "pending":
                    idx = 0
                elif (
                    any(k in ev_blob for k in ("worktree.merged", "đang merge", "merge vào main", "merged into main", "5/5"))
                    and "premerge" not in ev_blob
                    and "pre_merge" not in ev_blob
                ):
                    idx = 4
                elif any(k in ev_blob for k in ("pr review", "pr_review", "pr_owner", "pr_lead")):
                    idx = 3
                elif any(k in ev_blob for k in ("sandbox", "flutter test", "pytest", "verify", "micro_gate", "gate")):
                    idx = 2
                else:
                    idx = 1 if (mod_files or status == "running") else 0
            elif role == "BA":
                labels = ["Nhận lệnh", "Soạn Requirement", "Phản biện PM", "Xuất hồ sơ"]
                if status == "pending":
                    idx = 0
                elif any(k in ev_blob for k in ("artifact.approved", "gate.opened")):
                    idx = 3
                elif any(k in ev_blob for k in ("ba.challenger", "pm.review_ba", "song song ba:challenger")):
                    idx = 2
                else:
                    idx = 1
            elif role == "Architect":
                labels = ["Nhận lệnh", "Thiết kế ADR/DAG", "Spec-Kit & Review", "Xuất hồ sơ"]
                if status == "pending":
                    idx = 0
                elif any(k in ev_blob for k in ("artifact.approved", "gate.opened")):
                    idx = 3
                elif any(k in ev_blob for k in ("architect.tech_review", "pm.review_architect", "spec_kit.analyze", "principal tech review")):
                    idx = 2
                else:
                    idx = 1
            elif role == "QA":
                labels = ["Khởi tạo QA", "Sandbox Test", "Web Preview", "Chấm điểm QA"]
                if status == "pending":
                    idx = 0
                elif any(k in ev_blob for k in ("verdict", "convergence", "spec")):
                    idx = 3
                elif any(k in ev_blob for k in ("browser", "playwright", "preview", "screenshot")):
                    idx = 2
                else:
                    idx = 1
            elif role == "Deploy" or task_id.startswith("CI-"):
                labels = ["Đóng gói mã", "Đẩy GitHub CI", "Biên dịch APK", "Tải Artifact"]
                elapsed = _elapsed_sec(job.get("started_at") or job.get("created_at"))
                if status == "pending":
                    idx = 0
                elif any(k in ev_blob for k in ("download", "artifact")):
                    idx = 3
                elif elapsed > 20 or "github" in ev_blob or "run" in ev_blob:
                    idx = 2
                else:
                    idx = 1
            else:
                labels = ["Tiếp nhận", f"Phòng {role} phân tích", "Xuất hồ sơ"]
                idx = 0 if status == "pending" else 1

            steps = []
            for i, lbl in enumerate(labels):
                st = "done" if i < idx else ("active" if i == idx else "pending")
                steps.append({"label": lbl, "state": st})
            return steps, labels[min(idx, len(labels) - 1)]

        active_out: list[dict[str, Any]] = []
        for j in jobs:
            if j.get("status") not in ("running", "pending"):
                continue
            jid = j.get("id")
            tid = str(j.get("task_id") or "")
            raw_tid = re.sub(r"^(?:CODE|BUGFIX)-", "", tid, flags=re.I)
            job_since = str(j.get("started_at") or j.get("created_at") or "")
            j_evs = [
                e for e in events
                if (e.get("payload_json") or {}).get("job_id") == jid
                or (
                    not (e.get("payload_json") or {}).get("job_id")
                    and (not job_since or str(e.get("created_at") or "") >= job_since)
                    and (
                        (tid and tid in str(e.get("summary") or ""))
                        or (raw_tid and raw_tid != tid and raw_tid in str(e.get("summary") or ""))
                    )
                )
            ]
            mod_files = _scan_worktree_files(tid) if j.get("role") == "Coding" else []
            steps, cur_label = _build_steps(j, mod_files, j_evs)
            # store.list_events() returns newest-first (ORDER BY seq DESC), so index 0 is the latest event!
            latest_ev = j_evs[0] if j_evs else None
            raw_lt = getattr(engine, "_live_traces", {}).get(jid)
            live_trace_out = (
                {
                    "active": bool(raw_lt.get("active", True)),
                    "status": str(raw_lt.get("status") or ""),
                    "chars_received": int(raw_lt.get("chars_received") or 0),
                    "updated_at": float(raw_lt.get("updated_at") or 0.0),
                    "items": list(raw_lt.get("items") or [])[-25:],
                }
                if isinstance(raw_lt, dict)
                else None
            )
            active_out.append(
                {
                    "id": jid,
                    "task_id": tid,
                    "role": j.get("role"),
                    "title": j.get("title"),
                    "status": j.get("status"),
                    "worker_name": j.get("worker_name") or "",
                    "model_used": j.get("model_used") or "",
                    "attempt": j.get("attempt", 1),
                    "max_attempts": j.get("max_attempts", 1),
                    "started_at": j.get("started_at") or j.get("created_at"),
                    "elapsed_seconds": _elapsed_sec(j.get("started_at") or j.get("created_at")),
                    "current_step": cur_label,
                    "steps": steps,
                    "modified_files": mod_files,
                    "modified_count": len(mod_files),
                    "live_trace": live_trace_out,
                    "latest_event": {
                        "summary": latest_ev.get("summary") or latest_ev.get("event_type") or "",
                        "created_at": latest_ev.get("created_at") or "",
                    }
                    if latest_ev
                    else None,
                }
            )

        # Quick status for top-bar CTA prominence — reuse exact WorkspaceManager APK check
        apk_info: dict[str, Any] = {}
        try:
            if hasattr(engine.workspace_mgr, "get_apk_info"):
                apk_info = engine.workspace_mgr.get_apk_info(project_id) or {}
        except Exception:
            apk_info = {}
        apk_ready = bool(apk_info.get("available"))
        done_jobs = [j for j in jobs if j.get("status") in ("completed", "failed")]
        done_jobs.sort(
            key=lambda j: str(j.get("finished_at") or j.get("updated_at") or j.get("created_at") or ""),
            reverse=True,
        )
        last_done = done_jobs[0] if done_jobs else None
        return {
            "project_id": project_id,
            "stack": stack_spec.id,
            "is_flutter": "flutter" in stack_spec.id.lower(),
            "active_jobs": active_out,
            "has_apk": apk_ready,
            "apk_filename": apk_info.get("filename") or "" if apk_ready else "",
            "apk_size_mb": round(float(apk_info.get("size_bytes") or 0) / (1024 * 1024), 1) if apk_ready else 0,
            "apk_download_url": f"/api/projects/{project_id}/artifacts/apk/download" if apk_ready else "",
            "last_completed": {
                "task_id": last_done.get("task_id"),
                "role": last_done.get("role"),
                "status": last_done.get("status"),
                "title": last_done.get("title"),
                "finished_at": last_done.get("finished_at"),
            }
            if last_done
            else None,
        }

    @router.post("/projects/seed-demo")
    def seed_demo_project():
        """Create (or return existing) 0-API-key Demo Project showcasing all 5 stages, Mermaid diagrams, QA & Handover."""
        demo_name = "Demo: Trợ lý Học tập AI (Mẫu 5 giai đoạn)"
        for existing in store.list_projects():
            if existing.get("name") == demo_name:
                return {"created": False, "project": existing}

        proj = store.create_project(
            name=demo_name,
            product_type="Web / Local App",
            workspace_path="./workspaces/demo-study-copilot",
            verify_command="pytest -q",
            description=(
                "Dự án mẫu chạy thử KHÔNG CẦN API KEY cho sinh viên và giảng viên xem trọn quy trình 5 giai đoạn của AI Orchestrator: "
                "PM thu thập yêu cầu → BA lập đặc tả & phác thảo màn hình → Architect vẽ kiến trúc & chia Wave DAG → "
                "Coding thi công song song qua 17 Gate 0-token → QA kiểm thử độc lập → Deploy bàn giao."
            ),
            oversight_mode="steer",
            policy_json={"runtime_stack": "python-fastapi"},
        )
        pid = proj["id"]

        # 1. Realistic PM conversation transcript
        store.add_message(
            pid,
            sender="User",
            role="User",
            content="Làm giúp tôi ứng dụng Web quản lý Flashcard ôn thi môn Công nghệ Phần mềm: tạo bộ thẻ, ôn tập theo thuật toán lặp lại ngắt quãng (SM-2) và thống kê tỷ lệ nhớ.",
        )
        store.add_message(
            pid,
            sender="PM",
            role="PM",
            content=(
                "Đã tiếp nhận yêu cầu! Mình chốt phạm vi MVP gọn gàng (FastAPI + SQLite + giao diện web sạch, chạy 100% cục bộ):\n"
                "- **Quản lý Bộ thẻ & Flashcard**: Tạo/sửa/xóa thẻ hỏi-đáp theo môn học.\n"
                "- **Phiên ôn tập thông minh (SM-2)**: Tự tính ngày ôn tiếp theo dựa trên độ khó người học chọn (`Quên / Khó / Tốt / Dễ`).\n"
                "- **Dashboard tiến độ**: Tỷ lệ ghi nhớ, chuỗi ngày học (streak) và danh sách thẻ cần ôn hôm nay.\n\n"
                "Mình đã giao phòng **BA** lập Hồ sơ Đặc tả (`Requirement`) và phác thảo 3 màn hình để bạn duyệt ở **Gate #1**."
            ),
        )
        store.add_message(
            pid,
            sender="User",
            role="User",
            content="Hồ sơ BA và sơ đồ luồng rất rõ, duyệt Gate #1 và cho Architect thiết kế luôn nhé.",
        )
        store.add_message(
            pid,
            sender="PM",
            role="PM",
            content=(
                "✅ Đã duyệt **Gate #1 (Nghiệp vụ)** và **Gate #2 (Kiến trúc)** sau khi Cross-AI Principal Review xác nhận không có lỗi kiến trúc 1 chiều.\n"
                "- **Coding Pool** đã thi công 3 task song song trên Git Worktree cô lập, vượt qua toàn bộ **17 Gate 0-token** (cấm stub, cấm import ngược `shared/ → features/`, kiểm tra cú pháp AST).\n"
                "- **QA độc lập** đã chạy `pytest` trong Docker Sandbox (`--network none`): **18/18 test PASS**, kiểm tra giao diện 4 độ phân giải không vỡ layout.\n"
                "- **Deploy** đã sẵn sàng bản đóng gói bàn giao tại tab **Hồ sơ & Sơ đồ → Deployment Manifest**."
            ),
        )

        # 2. Complete 5-stage structured artifacts with Mermaid diagrams
        store.save_artifact(
            pid,
            kind="requirement",
            title="Requirement · Trợ lý Flashcard SM-2",
            stage_label="Giai đoạn 1",
            owner_role="BA",
            status="approved",
            created_by="BA (Demo)",
            data={
                "summary": "Ứng dụng web cục bộ giúp sinh viên tạo bộ thẻ học tập và ôn thi theo thuật toán Spaced Repetition (SM-2), lưu bền vững trong SQLite.",
                "goals": [
                    "Tạo & phân loại bộ thẻ theo môn học trong < 10 giây",
                    "Lập lịch ôn tập thông minh SM-2 giảm 40% thời gian học vẹt",
                    "Thống kê tỷ lệ ghi nhớ trực quan theo từng chủ đề",
                ],
                "requirements": [
                    {"id": "REQ-01", "title": "CRUD Bộ thẻ & Flashcard", "priority": "P0", "acceptance": "Tạo, sửa, xóa và tìm kiếm thẻ không cần reload trang."},
                    {"id": "REQ-02", "title": "Thuật toán ôn tập SM-2", "priority": "P0", "acceptance": "Chấm mức 0-5 tự động cập nhật easiness_factor, interval và due_date."},
                    {"id": "REQ-03", "title": "Thống kê tiến độ & Streak", "priority": "P1", "acceptance": "Hiển thị số thẻ đến hạn hôm nay, tỷ lệ nhớ 7 ngày và chuỗi ngày học."},
                ],
                "screen_blueprints": [
                    {
                        "id": "SCR-01",
                        "name": "Trang chủ & Bộ thẻ",
                        "requirement_ids": ["REQ-01", "REQ-03"],
                        "purpose": "Tổng quan thẻ đến hạn hôm nay và danh sách bộ thẻ theo môn.",
                        "layout_zones": ["Topbar: Tìm kiếm + Nút Tạo bộ thẻ", "Thẻ thống kê: Cần ôn hôm nay / Streak / Tỷ lệ nhớ", "Lưới bộ thẻ môn học"],
                        "primary_actions": ["Bắt đầu ôn ngay", "Tạo bộ thẻ mới"],
                        "next_screens": ["SCR-02", "SCR-03"],
                    },
                    {
                        "id": "SCR-02",
                        "name": "Phiên ôn tập SM-2",
                        "requirement_ids": ["REQ-02"],
                        "purpose": "Lật thẻ hỏi-đáp và chấm mức độ nhớ để lên lịch lại.",
                        "layout_zones": ["Thanh tiến độ phiên học", "Thẻ Flashcard 2 mặt (Hỏi / Đáp)", "4 nút đánh giá: Quên / Khó / Tốt / Dễ"],
                        "primary_actions": ["Lật đáp án", "Chấm điểm nhớ"],
                        "next_screens": ["SCR-01"],
                    },
                ],
            },
            diagrams=[
                {
                    "title": "Luồng người học (User Flow)",
                    "kind": "flowchart",
                    "source": (
                        'flowchart LR\n'
                        '    U["Sinh viên mở ứng dụng"] --> D["Trang chủ & Thẻ đến hạn"]\n'
                        '    D -->|Chọn bộ thẻ| R["Phiên ôn tập SM-2"]\n'
                        '    R --> F["Lật xem đáp án"]\n'
                        '    F --> G{"Đánh giá mức nhớ"}\n'
                        '    G -->|"Quên / Khó"| S1["Ôn lại sau 1 ngày"]\n'
                        '    G -->|"Tốt / Dễ"| S2["Tăng chu kỳ ôn SM-2"]\n'
                        '    S1 --> K["Cập nhật Streak & Thống kê"]\n'
                        '    S2 --> K'
                    ),
                }
            ],
        )

        store.save_artifact(
            pid,
            kind="adr",
            title="Architecture Decision (ADR) · Clean 1-Way Modular",
            stage_label="Giai đoạn 2",
            owner_role="Architect",
            status="approved",
            created_by="Architect (Demo)",
            data={
                "architecture_style": "Layered 1-Way Flow (FastAPI + SQLite + Vanilla JS)",
                "summary": "Tách rõ tầng shared/ (SM-2 engine, DB schema) và features/ (decks, study, stats); 17 Gate 0-token cấm tuyệt đối import ngược từ shared lên features.",
                "decisions": [
                    {"id": "ADR-01", "title": "Thuật toán SM-2 thuần hàm trong shared/sm2.py", "rationale": "Dễ kiểm thử đơn vị 100% deterministic không phụ thuộc DB hay HTTP."},
                    {"id": "ADR-02", "title": "SQLite WAL Mode + FastAPI", "rationale": "Cài 0 phụ thuộc ngoài, chạy offline hoàn toàn trong Docker Sandbox."},
                ],
            },
            diagrams=[
                {
                    "title": "Kiến trúc 1 chiều (1-Way Flow Architecture)",
                    "kind": "flowchart",
                    "source": (
                        'flowchart TD\n'
                        '    UI["Web UI (HTML / CSS / JS)"] --> API["FastAPI Routers (features/)"]\n'
                        '    API --> SM2["SM-2 Scheduler (shared/sm2.py)"]\n'
                        '    API --> DB["SQLite Repository (shared/db.py)"]\n'
                        '    DB --> FILE[("study_copilot.db")]'
                    ),
                }
            ],
        )

        store.save_artifact(
            pid,
            kind="api_contract",
            title="API Contract · REST Endpoints",
            stage_label="Giai đoạn 2",
            owner_role="Architect",
            status="approved",
            created_by="Architect (Demo)",
            data={
                "base_url": "/api",
                "endpoints": [
                    {"method": "GET", "path": "/api/decks", "summary": "Lấy danh sách bộ thẻ kèm số thẻ đến hạn"},
                    {"method": "POST", "path": "/api/decks/{id}/cards", "summary": "Thêm flashcard mới vào bộ thẻ"},
                    {"method": "POST", "path": "/api/study/review", "summary": "Ghi nhận kết quả ôn và tính ngày ôn SM-2 tiếp theo"},
                    {"method": "GET", "path": "/api/stats/summary", "summary": "Thống kê streak và tỷ lệ ghi nhớ 7 ngày"},
                ],
            },
        )

        store.save_artifact(
            pid,
            kind="task_contract",
            title="Task Contract · Wave DAG Song Song",
            stage_label="Giai đoạn 2",
            owner_role="Architect",
            status="approved",
            created_by="Architect (Demo)",
            data={
                "summary": "Chia thành 3 Wave độc lập để Coding Pool chạy song song trên các Git Worktree riêng mà không xung đột file.",
                "tasks": [
                    {"id": "TASK-01", "wave": 1, "title": "Lõi SM-2 & SQLite Repository (shared/)", "files": ["shared/sm2.py", "shared/db.py"], "status": "done"},
                    {"id": "TASK-02", "wave": 2, "title": "REST API Bộ thẻ & Phiên ôn tập (features/)", "files": ["features/decks.py", "features/study.py"], "status": "done"},
                    {"id": "TASK-03", "wave": 2, "title": "Giao diện Web Flashcard & Thống kê", "files": ["web/index.html", "web/app.js"], "status": "done"},
                ],
            },
            diagrams=[
                {
                    "title": "Biểu đồ phụ thuộc Wave DAG",
                    "kind": "flowchart",
                    "source": (
                        'flowchart LR\n'
                        '    T1["Wave 1: TASK-01 Lõi SM-2 & DB"] --> T2["Wave 2: TASK-02 REST API"]\n'
                        '    T1 --> T3["Wave 2: TASK-03 Web UI"]\n'
                        '    T2 --> QA["Wave 3: QA Sandbox & 4-Viewport Audit"]\n'
                        '    T3 --> QA'
                    ),
                }
            ],
        )

        store.save_artifact(
            pid,
            kind="source_code",
            title="Source Code · Tổng hợp Merge 3 Worktree",
            stage_label="Giai đoạn 3",
            owner_role="Coding",
            status="approved",
            created_by="Coding Pool (Demo)",
            data={
                "summary": "3/3 Task đã vượt qua 17 Gate 0-token, Cross-AI PR Diff Review và merge sạch vào nhánh main.",
                "files_changed": ["shared/sm2.py", "shared/db.py", "features/decks.py", "features/study.py", "web/index.html", "web/app.js", "tests/test_sm2.py"],
                "gates_passed": ["AST Syntax Gate", "1-Way Flow Architecture Guard", "No-Stub Guard", "Anti-Test-Weakening Gate"],
            },
        )

        store.save_artifact(
            pid,
            kind="test_result",
            title="Test Result · QA Độc lập PASS (18/18)",
            stage_label="Giai đoạn 4",
            owner_role="QA",
            status="approved",
            created_by="QA (Demo)",
            data={
                "verdict": "PASS",
                "summary": "Toàn bộ 18 test tự động đạt 100% trong Docker Sandbox air-gapped (--network none); kiểm tra UI trên 4 kích thước màn hình không lỗi tràn khung.",
                "command": "pytest -q",
                "passed": 18,
                "failed": 0,
                "checks": [
                    {"name": "Unit tests SM-2 & API", "status": "PASS", "detail": "18 passed in 0.42s"},
                    {"name": "17 Harness Micro-Gates (0-token)", "status": "PASS", "detail": "0 violations"},
                    {"name": "4-Viewport Visual Check", "status": "PASS", "detail": "Desktop, Laptop, Tablet, Mobile OK"},
                ],
            },
        )

        store.save_artifact(
            pid,
            kind="deployment_manifest",
            title="Deployment Manifest · Sẵn sàng bàn giao",
            stage_label="Giai đoạn 5",
            owner_role="Deploy",
            status="approved",
            created_by="Deploy (Demo)",
            data={
                "summary": "Dự án mẫu hoàn tất 5 giai đoạn. Có thể xuất gói bàn giao (.zip) từ menu '⋯ Khác' trên thanh công cụ.",
                "start_command": "uvicorn app:app --host 0.0.0.0 --port 8000",
                "preview": {"port": 8000, "note": "Dự án mẫu chỉ đọc (Demo Snapshot) — tạo dự án thật để chạy Docker Preview trực tiếp."},
                "handover_checklist": [
                    "Đủ 7 hồ sơ kỹ thuật & 3 sơ đồ Mermaid chuẩn",
                    "18/18 kiểm thử tự động PASS trong Sandbox",
                    "Đạt chuẩn kiến trúc 1 chiều & 17 Gate 0-token",
                ],
            },
        )

        # 3. Sample completed jobs across all 5 stages (for Board & Executive Dashboard)
        demo_jobs = [
            ("BA-01", "BA", "Lập đặc tả Requirement & Phác thảo màn hình", 1, "Demo-BA", "demo-model", 18),
            ("ARCH-01", "Architect", "Thiết kế kiến trúc ADR, API Contract & Wave DAG", 2, "Demo-Arch", "demo-model", 24),
            ("TASK-01", "Coding", "Thi công lõi thuật toán SM-2 & SQLite Repository", 3, "Demo-Dev-1", "demo-model", 41),
            ("TASK-02", "Coding", "Thi công REST API Bộ thẻ & Phiên ôn tập", 3, "Demo-Dev-2", "demo-model", 36),
            ("TASK-03", "Coding", "Thi công giao diện Web Flashcard & Thống kê", 3, "Demo-Dev-1", "demo-model", 45),
            ("QA-01", "QA", "Kiểm thử độc lập Sandbox (--network none) & 4-Viewport Audit", 4, "Demo-QA", "demo-model", 29),
            ("DEPLOY-01", "Deploy", "Đóng gói Deployment Manifest & Hồ sơ bàn giao", 5, "Demo-Deploy", "demo-model", 12),
        ]
        for tid, role, title, wave, worker, model, dur in demo_jobs:
            job = store.enqueue_job(pid, task_id=tid, role=role, title=title, payload={"demo": True}, wave=wave, max_attempts=1)
            store.complete_job(
                job["id"],
                worker_name=worker,
                model_used=model,
                result={"ok": True, "summary": f"Hoàn tất {title} (Demo Snapshot)", "duration_s": dur},
                metrics={"duration_s": dur, "input_tokens": 1200, "cached_tokens": 900, "output_tokens": 450, "zero_token_gates": 17},
            )

        store.update_project(pid, stage=5, status="completed")
        store.add_event(
            pid,
            "System",
            "demo.seeded",
            "Đã nạp Dự án Mẫu 5 giai đoạn (0 cần API Key) để xem thử quy trình trọn gói.",
            {"demo": True},
        )
        return {"created": True, "project": store.get_project(pid)}

    @router.get("/projects/{project_id}/git/commit/{commit_sha}")
    def get_project_git_commit_diff(project_id: str, commit_sha: str):
        """Return structured git show (--stat + unified diff) for developer code review in the UI."""
        import subprocess

        require_project(project_id)
        sha = str(commit_sha or "").strip()
        if not re.fullmatch(r"[0-9a-fA-F]{6,40}", sha):
            raise HTTPException(400, "Mã commit SHA không hợp lệ.")
        ws_dir = (
            engine.workspace_mgr.project_dir(project_id)
            if hasattr(engine.workspace_mgr, "project_dir")
            else None
        )
        if not ws_dir or not (ws_dir / ".git").exists():
            raise HTTPException(404, "Dự án chưa có Git Workspace để xem diff.")
        try:
            meta_raw = subprocess.check_output(
                ["git", "-C", str(ws_dir), "show", "-s", "--format=%H%n%an%n%ai%n%s", sha],
                text=True,
                timeout=5,
                stderr=subprocess.DEVNULL,
            ).splitlines()
            stat_out = subprocess.check_output(
                ["git", "-C", str(ws_dir), "show", "-m", "--first-parent", "--stat", "--format=", "--no-color", sha],
                text=True,
                timeout=5,
                stderr=subprocess.DEVNULL,
            ).strip()
            patch_out = subprocess.check_output(
                ["git", "-C", str(ws_dir), "show", "-m", "--first-parent", "--patch", "--format=", "--no-color", sha],
                text=True,
                timeout=8,
                stderr=subprocess.DEVNULL,
            )
        except subprocess.CalledProcessError as exc:
            raise HTTPException(404, f"Không tìm thấy commit `{sha}` trong Git Workspace.") from exc
        except Exception as exc:
            raise HTTPException(500, f"Lỗi đọc git diff: {exc}") from exc

        max_chars = 240_000
        truncated = len(patch_out) > max_chars
        if truncated:
            patch_out = patch_out[:max_chars] + "\n... (Diff quá dài, đã rút gọn 240KB đầu — tải mã nguồn .zip hoặc xem trực tiếp trong repo) ..."
        return {
            "sha": (meta_raw[0] if len(meta_raw) > 0 else sha)[:12],
            "full_sha": meta_raw[0] if len(meta_raw) > 0 else sha,
            "author": meta_raw[1] if len(meta_raw) > 1 else "",
            "date": meta_raw[2] if len(meta_raw) > 2 else "",
            "subject": meta_raw[3] if len(meta_raw) > 3 else "",
            "stat": stat_out,
            "diff": patch_out,
            "truncated": truncated,
        }

