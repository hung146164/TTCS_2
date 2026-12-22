"""
Flow: Web UI / API -> PluginRegistryStore (Git HTTPS install/update/remove + Pre-warm + Project toggle) -> JSON response
Public: build_plugins_router
Depends: fastapi, pydantic, core.plugin_registry, core.db, core.engine.dispatcher
CalledBy: app
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from core.db import CoreStore
from core.engine.dispatcher import OrchestrationEngine
from core.plugin_registry import PluginRegistryStore
from core.runtime_stacks import get_runtime_stack


class PluginInstallBody(BaseModel):
    repo_url: str = Field(..., min_length=10, max_length=500)
    branch: str = Field(default="", max_length=80)


class ProjectPluginsBody(BaseModel):
    plugin_ids: list[str] = Field(default_factory=list, max_length=20)


def build_plugins_router(
    *,
    registry: PluginRegistryStore,
    store: CoreStore,
    engine: OrchestrationEngine,
) -> APIRouter:
    router = APIRouter(prefix="/api")

    def _prewarm_plugin(repo_dir: Path, meta: dict[str, Any]) -> dict[str, Any]:
        """Pre-warm Flutter pub-cache once during install so `--network none` Sandbox works instantly."""
        stack = str(meta.get("stack") or "")
        if stack != "flutter-mobile":
            return {"status": "ok", "detail": f"Stack `{stack}` không cần pre-warm Flutter cache."}
        if not engine.sandbox.enabled or not hasattr(engine.sandbox, "run_install"):
            return {"status": "skipped", "detail": "Docker Sandbox chưa bật — sẽ cài dependency ở Pha 1 lúc code."}
        # Stage temporarily under workspaces/.plugin_prewarm_<id> so sandbox-flutter can mount it cleanly
        stage_rel = f".plugin_prewarm_{meta['id']}"
        stage_abs = engine.workspace_mgr.root / stage_rel
        try:
            import shutil

            if stage_abs.exists():
                shutil.rmtree(stage_abs, ignore_errors=True)
            shutil.copytree(
                repo_dir,
                stage_abs,
                ignore=lambda _d, names: [n for n in names if n in (".git", ".dart_tool", "build", "example")],
            )
            stack_spec = get_runtime_stack("flutter-mobile")
            res = engine.sandbox.run_install(
                project_id=f"plugin-{meta['id']}",
                workdir_rel=stage_rel,
                commands=["flutter pub get"],
                timeout_seconds=180,
                image=stack_spec.sandbox_image,
            )
            if res.get("ok"):
                return {"status": "ok", "detail": f"Đã pre-warm Flutter pub-cache ({res.get('duration_s', 0)}s)"}
            return {"status": "warn", "detail": f"Pre-warm exit {res.get('exit_code')}: {str(res.get('logs') or '')[-220:]}"}
        finally:
            import shutil

            shutil.rmtree(stage_abs, ignore_errors=True)

    def _resolve_github_token() -> str:
        ci_store = getattr(engine, "github_ci_store", None)
        if ci_store and hasattr(ci_store, "get_secret_config"):
            try:
                cfg = ci_store.get_secret_config() or {}
                return str(cfg.get("token") or "").strip()
            except Exception:
                return ""
        return ""

    @router.get("/plugins")
    def list_plugins():
        return {"plugins": registry.list_plugins()}

    @router.post("/plugins/install", status_code=201)
    async def install_plugin(body: PluginInstallBody):
        try:
            record = await asyncio.to_thread(
                registry.install_from_git,
                body.repo_url,
                branch=body.branch,
                github_token=_resolve_github_token(),
                prewarm_fn=_prewarm_plugin,
            )
            return {"ok": True, "plugin": record}
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(400, str(exc)) from exc

    @router.post("/plugins/{plugin_id}/update")
    async def update_plugin(plugin_id: str):
        try:
            record = await asyncio.to_thread(
                registry.update_plugin,
                plugin_id,
                github_token=_resolve_github_token(),
                prewarm_fn=_prewarm_plugin,
            )
            return {"ok": True, "plugin": record}
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(400, str(exc)) from exc

    @router.delete("/plugins/{plugin_id}")
    def delete_plugin(plugin_id: str):
        if not registry.remove_plugin(plugin_id):
            raise HTTPException(404, f"Plugin `{plugin_id}` không tồn tại")
        return {"ok": True, "removed": plugin_id}

    @router.post("/projects/{project_id}/plugins")
    async def set_project_plugins(project_id: str, body: ProjectPluginsBody):
        proj = store.get_project(project_id)
        if not proj:
            raise HTTPException(404, "Dự án không tồn tại")
        valid_ids: list[str] = []
        for pid in body.plugin_ids:
            p = registry.get_plugin(pid)
            if p and p["id"] not in valid_ids:
                valid_ids.append(p["id"])
        pol = dict(proj.get("policy_json") or {})
        pol["enabled_plugins"] = valid_ids
        if valid_ids and pol.get("network_install") != "allow":
            pol["network_install"] = "allow"
        store.update_project(project_id, policy_json=pol)

        vendored: list[dict[str, Any]] = []
        if valid_ids:
            async with engine._git_lock(project_id):
                repo_dir = await asyncio.to_thread(engine.workspace_mgr.ensure_repo, project_id, proj["name"])
                vendored = await asyncio.to_thread(registry.vendor_plugins_into_project, repo_dir, valid_ids)
                if vendored:
                    await asyncio.to_thread(
                        engine.workspace_mgr.commit_direct,
                        project_id,
                        [],
                        f"chore(plugins): vendor {', '.join(v['id'] for v in vendored)}",
                    )
            store.add_event(
                project_id,
                "System",
                "plugins.updated",
                f"🧩 Đã bật & vendor {len(vendored)} plugin vào dự án: {', '.join(v['id'] for v in vendored)}",
                {"enabled_plugins": valid_ids, "vendored": vendored},
            )
        return {"ok": True, "enabled_plugins": valid_ids, "vendored": vendored}

    return router
