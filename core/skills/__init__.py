"""
Domain: Modular Stack Skills loader (per-stack Engineering Playbooks injected selectively into prompts).
Public: load_stack_skill, list_stack_skills
Depends: pathlib
CalledBy: core.engine.stage_architect, core.engine.stage_coding
"""
from __future__ import annotations

from pathlib import Path

SKILLS_DIR = Path(__file__).parent

STACK_SKILL_MAP = {
    "flutter-mobile": "flutter_mobile.md",
    "python-fastapi": "python_fastapi.md",
    "fullstack-py-node": "python_fastapi.md",
    "node-react-vite": "node_react.md",
}


def load_stack_skill(stack_id: str | None) -> str:
    """Return the concise Markdown playbook for the active runtime stack (empty string if none)."""
    fname = STACK_SKILL_MAP.get((stack_id or "").strip().lower(), "")
    if not fname:
        return ""
    target = SKILLS_DIR / fname
    if not target.is_file():
        return ""
    return target.read_text(encoding="utf-8").strip()


def list_stack_skills() -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for stack_id, fname in STACK_SKILL_MAP.items():
        p = SKILLS_DIR / fname
        if p.is_file():
            out.append({"stack_id": stack_id, "file": f"core/skills/{fname}", "chars": str(p.stat().st_size)})
    return out
