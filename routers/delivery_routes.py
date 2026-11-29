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
from typing import Any, Callable

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response, StreamingResponse

from core.android_qa import check_android_device_status, run_android_device_qa, select_compatible_apk
from core.db import CoreStore
from core.engine import OrchestrationEngine
from core.runtime_stacks import get_runtime_stack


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
        slug = "".join(c if c.isalnum() or c in "-_" else "-" for c in proj["name"].lower()).strip("-") or "app"
        mode_tag = apk.get("build_mode") or ("release" if "release" in apk.get("filename", "") else "debug")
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
        store.add_event(
            project_id,
            "User",
            "handover.exported",
            f"Đã xuất Gói Bàn Giao Khách Hàng `{fname}` ({round(len(zip_bytes)/1024, 1)} KB)",
            {"filename": fname, "size_bytes": len(zip_bytes)},
        )
        return Response(
            content=zip_bytes,
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="{fname}"',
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

