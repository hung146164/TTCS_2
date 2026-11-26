"""Multi-Stack Custom Runtime Image Presets & 2-Phase Install Helpers (Phase 3)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class RuntimeStackSpec:
    id: str
    label: str
    sandbox_image: str
    default_tech_constraints: str
    default_verify_commands: tuple[str, ...]
    default_start_command: str
    description: str
    supports_python: bool = False
    supports_node: bool = False
    supports_flutter: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "sandbox_image": self.sandbox_image,
            "default_tech_constraints": self.default_tech_constraints,
            "default_verify_commands": list(self.default_verify_commands),
            "default_start_command": self.default_start_command,
            "description": self.description,
            "supports_python": self.supports_python,
            "supports_node": self.supports_node,
            "supports_flutter": self.supports_flutter,
        }


RUNTIME_STACKS: dict[str, RuntimeStackSpec] = {
    "python-fastapi": RuntimeStackSpec(
        id="python-fastapi",
        label="Python 3.12 · FastAPI + SQLite + Jinja2/HTMX",
        sandbox_image="ai-orchestrator-sandbox:latest",
        default_tech_constraints=(
            "Python 3.12 + FastAPI + SQLAlchemy 2 + SQLite WAL + Jinja2 SSR + Vanilla JS/CSS "
            "(có sẵn openpyxl, pillow, httpx, pytest, node trong Docker Sandbox)"
        ),
        default_verify_commands=("python3 -m compileall -q .", "pytest -v"),
        default_start_command="uvicorn app.main:app --host 0.0.0.0 --port 8000",
        description="Phù hợp web app đầy đủ nhanh, gọn, chạy ổn định 100% offline; có sẵn openpyxl & pillow.",
        supports_python=True,
        supports_node=True,
    ),
    "node-react-vite": RuntimeStackSpec(
        id="node-react-vite",
        label="Node 22 · React / Vite / Express (JS/TS)",
        sandbox_image="ai-orchestrator-sandbox-node:latest",
        default_tech_constraints=(
            "Node.js 22 + Express/Vite + React hoặc Vanilla ESM + SQLite/JSON store "
            "(chạy trên cổng 8000 trong Docker Sandbox Node)"
        ),
        default_verify_commands=("node -v", "npm test --if-present"),
        default_start_command="PORT=8000 npm start",
        description="Dành cho ứng dụng JavaScript/TypeScript, React/Vite SPA hoặc API Express.",
        supports_python=False,
        supports_node=True,
    ),
    "fullstack-py-node": RuntimeStackSpec(
        id="fullstack-py-node",
        label="Fullstack · FastAPI API + Frontend JS/Node",
        sandbox_image="ai-orchestrator-sandbox:latest",
        default_tech_constraints=(
            "Backend Python FastAPI + SQLite + Frontend JS hiện đại (Node 20+ có sẵn để build/kiểm cú pháp)"
        ),
        default_verify_commands=("python3 -m compileall -q .", "pytest -v"),
        default_start_command="uvicorn app.main:app --host 0.0.0.0 --port 8000",
        description="Kết hợp cả Python và Node.js trong cùng Sandbox.",
        supports_python=True,
        supports_node=True,
    ),
    "flutter-mobile": RuntimeStackSpec(
        id="flutter-mobile",
        label="Flutter 3 · Mobile App (Android APK + Web Preview)",
        sandbox_image="ai-orchestrator-sandbox-flutter:latest",
        default_tech_constraints=(
            "Flutter 3 (Dart, Material 3) — chạy song song Web Preview (build/web tại cổng 8000) "
            "và biên dịch Android APK (build/app/outputs/flutter-apk/app-debug.apk). "
            "Chỉ dùng thư viện chuẩn Flutter Material 3 / Cupertino (không đòi tải gói ngoài nếu offline), "
            "giữ nguyên cấu trúc android/ và web/ đã scaffold sẵn."
        ),
        default_verify_commands=("flutter analyze --no-pub --no-fatal-infos", "flutter test --no-pub"),
        default_start_command="python3 -m http.server 8000 --bind 0.0.0.0 -d build/web",
        description="Xây dựng ứng dụng Mobile Android bằng Flutter 3 — vừa xem thử giao diện mobile trên trình duyệt, vừa tải thẳng file .apk cài lên điện thoại!",
        supports_flutter=True,
    ),
}

VALID_RUNTIME_STACKS = tuple(RUNTIME_STACKS.keys())
DEFAULT_RUNTIME_STACK = "python-fastapi"
QA_BROWSER_IMAGE = "ai-orchestrator-sandbox-qa:latest"
FLUTTER_SANDBOX_IMAGE = "ai-orchestrator-sandbox-flutter:latest"


def normalize_runtime_stack(stack: str | None) -> str:
    key = (stack or DEFAULT_RUNTIME_STACK).strip().lower()
    return key if key in RUNTIME_STACKS else DEFAULT_RUNTIME_STACK


def get_runtime_stack(stack: str | None) -> RuntimeStackSpec:
    return RUNTIME_STACKS[normalize_runtime_stack(stack)]


def list_runtime_stacks() -> list[dict[str, Any]]:
    return [spec.to_dict() for spec in RUNTIME_STACKS.values()]
