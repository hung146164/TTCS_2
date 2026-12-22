"""
Domain: Modular Stack Skills & Multi-Industry Domain Playbooks loader (0-token selective injection).
Public: load_stack_skill, list_stack_skills, load_domain_playbook, list_domain_playbooks
Depends: pathlib
CalledBy: core.engine.stage_pm_ba, core.engine.stage_architect, core.engine.stage_coding
"""
from __future__ import annotations

from pathlib import Path

SKILLS_DIR = Path(__file__).parent
DOMAINS_DIR = SKILLS_DIR / "domains"

STACK_SKILL_MAP = {
    "flutter-mobile": "flutter_mobile.md",
    "python-fastapi": "python_fastapi.md",
    "fullstack-py-node": "python_fastapi.md",
    "node-react-vite": "node_react.md",
}

DOMAIN_PLAYBOOK_RULES: list[tuple[str, str, tuple[str, ...]]] = [
    (
        "realtime_media_mobile",
        "realtime_media_mobile.md",
        ("game", "voice", "speech", "giọng nói", "phát âm", "mic", "micro", "audio", "camera", "asr", "stt", "onnx", "khủng long", "mobile"),
    ),
    (
        "ecommerce",
        "ecommerce.md",
        ("shop", "store", "bán hàng", "thương mại", "ecommerce", "e-commerce", "giỏ hàng", "cart", "checkout", "pos", "quán", "nhà hàng", "order", "đơn hàng"),
    ),
    (
        "saas_crm",
        "saas_crm.md",
        ("crm", "saas", "erp", "dashboard", "admin", "quản lý", "nhân sự", "khách hàng", "kế toán", "ledger", "kho", "inventory", "rbac", "portal"),
    ),
    (
        "ai_rag_automation",
        "ai_rag_automation.md",
        ("rag", "chatbot", "trợ lý ai", "llm", "agent", "workflow", "automation", "tự động hóa", "tìm kiếm tài liệu", "vector"),
    ),
    (
        "landing_agency",
        "landing_agency.md",
        ("landing", "portfolio", "giới thiệu công ty", "agency", "marketing", "blog", "profile", "showcase"),
    ),
]


def load_product_quality_playbook() -> str:
    """Return the Studio Product, Game Design & Behavioral Psychology playbook."""
    target = SKILLS_DIR / "product_game_quality.md"
    if not target.is_file():
        return ""
    return target.read_text(encoding="utf-8").strip()


def load_stack_skill(stack_id: str | None) -> str:
    """Return the concise Markdown playbook for the active runtime stack (empty string if none)."""
    norm = (stack_id or "").strip().lower()
    fname = STACK_SKILL_MAP.get(norm, "")
    if not fname:
        return ""
    target = SKILLS_DIR / fname
    if not target.is_file():
        return ""
    content = target.read_text(encoding="utf-8").strip()
    if norm == "flutter-mobile":
        quality = load_product_quality_playbook()
        if quality:
            content = f"{content}\n\n---\n\n{quality}"
    return content


def load_domain_playbook(
    *,
    product_type: str = "",
    description: str = "",
    stack_id: str = "",
) -> tuple[str, str]:
    """0-token industry playbook matcher returning `(domain_id, markdown_content)`."""
    blob = f"{product_type} {description} {stack_id}".lower()
    best_id = ""
    best_file = ""
    best_hits = 0
    for dom_id, fname, keywords in DOMAIN_PLAYBOOK_RULES:
        hits = sum(1 for kw in keywords if kw in blob)
        if dom_id == "realtime_media_mobile" and (stack_id or "").strip().lower() == "flutter-mobile":
            hits += 1
        if hits > best_hits:
            best_hits = hits
            best_id = dom_id
            best_file = fname
    if not best_file or best_hits <= 0:
        return "", ""
    target = DOMAINS_DIR / best_file
    if not target.is_file():
        return "", ""
    return best_id, target.read_text(encoding="utf-8").strip()


def list_stack_skills() -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for stack_id, fname in STACK_SKILL_MAP.items():
        p = SKILLS_DIR / fname
        if p.is_file():
            out.append({"stack_id": stack_id, "file": f"core/skills/{fname}", "chars": str(p.stat().st_size)})
    return out


def list_domain_playbooks() -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for dom_id, fname, _ in DOMAIN_PLAYBOOK_RULES:
        p = DOMAINS_DIR / fname
        if p.is_file():
            out.append({"domain_id": dom_id, "file": f"core/skills/domains/{fname}", "chars": str(p.stat().st_size)})
    return out
