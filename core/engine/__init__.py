"""
Domain: Package facade for AI Orchestrator Engine (backwards-compatible public exports).
Public: OrchestrationEngine, DiagramRepairBundle
Depends: core.engine.dispatcher, core.engine.prompts
CalledBy: app.py, routers.*, tests
"""
from .dispatcher import OrchestrationEngine
from .prompts import (
    ARCHITECT_SYSTEM_PROMPT,
    BA_SYSTEM_PROMPT,
    CODING_AGENTIC_PROMPT,
    CODING_SYSTEM_PROMPT,
    DEPLOY_SYSTEM_PROMPT,
    DiagramRepairBundle,
    PM_SYSTEM_PROMPT,
    QA_ADVERSARIAL_SYSTEM_PROMPT,
    QA_SYSTEM_PROMPT,
    STUDIO_UI_DESIGN_STANDARD,
)

__all__ = [
    "OrchestrationEngine",
    "DiagramRepairBundle",
    "PM_SYSTEM_PROMPT",
    "BA_SYSTEM_PROMPT",
    "STUDIO_UI_DESIGN_STANDARD",
    "ARCHITECT_SYSTEM_PROMPT",
    "CODING_AGENTIC_PROMPT",
    "CODING_SYSTEM_PROMPT",
    "QA_ADVERSARIAL_SYSTEM_PROMPT",
    "QA_SYSTEM_PROMPT",
    "DEPLOY_SYSTEM_PROMPT",
]
