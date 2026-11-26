"""
Domain: Workspace API router facade assembling Projects, Gates, and Delivery/SSE sub-routers.
Public: create_workspace_router
Depends: routers.projects_routes, routers.gates_routes, routers.delivery_routes
CalledBy: app.py, tests
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from core.db import CoreStore
from core.engine import OrchestrationEngine
from .delivery_routes import register_delivery_routes
from .gates_routes import register_gate_routes
from .projects_routes import register_project_routes


def create_workspace_router(store: CoreStore, engine: OrchestrationEngine) -> APIRouter:
    router = APIRouter(prefix="/api", tags=["workspace"])

    def require_project(project_id: str) -> dict[str, Any]:
        proj = store.get_project(project_id)
        if not proj:
            raise HTTPException(404, "Không tìm thấy dự án")
        return proj

    register_project_routes(router, store, engine, require_project)
    register_gate_routes(router, store, engine, require_project)
    register_delivery_routes(router, store, engine, require_project)
    return router
