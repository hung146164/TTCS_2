"""
Domain: 0-Token Deterministic Deploy Templates for Standard Runtime Stacks (Flutter, Python FastAPI, Node).
Public: build_deterministic_deploy_envelope
Depends: core.contracts.DeployResponseEnvelope
CalledBy: core.engine.stage_deploy
"""
from __future__ import annotations

from .contracts import DeployResponseEnvelope


def build_deterministic_deploy_envelope(
    *,
    project_name: str,
    file_tree: list[str],
    stack_id: str,
) -> DeployResponseEnvelope | None:
    """
    Generate production-ready Dockerfile, compose.yaml, and start_command at 0 LLM tokens for known stacks.
    Returns None for custom/unrecognized layouts so Deploy seamlessly falls back to LLM.
    """
    tree = set(file_tree or [])
    is_flutter = stack_id == "flutter-mobile" or "pubspec.yaml" in tree
    if is_flutter:
        return DeployResponseEnvelope(
            summary=f"Đóng gói chuẩn Flutter 3 (Android APK + Web Preview offline) cho {project_name} (0-token template).",
            stack_runtime="flutter-3-web-android",
            start_command="python3 -m http.server 8000 --bind 0.0.0.0 -d build/web",
            dockerfile=(
                "FROM ghcr.io/cirruslabs/flutter:stable AS build\n"
                "WORKDIR /app\n"
                "COPY . .\n"
                "RUN flutter pub get && flutter build web --release --no-wasm-dry-run\n\n"
                "FROM python:3.12-slim\n"
                "WORKDIR /app\n"
                "COPY --from=build /app/build/web /app/build/web\n"
                "EXPOSE 8000\n"
                'CMD ["python3", "-m", "http.server", "8000", "--bind", "0.0.0.0", "-d", "build/web"]\n'
            ),
            compose_yaml=(
                "services:\n"
                "  app:\n"
                "    build: .\n"
                "    ports:\n"
                '      - "8000:8000"\n'
                "    restart: unless-stopped\n"
            ),
            env_example="",
            run_instructions=[
                "Mở Web Preview ngay trên trình duyệt tại cổng 8000 (hoặc cổng Preview Docker của Orchestrator).",
                "Tải file Android Release APK (`app-release.apk`) để cài trực tiếp lên điện thoại Android.",
                "Để tự chạy độc lập bằng Docker: `docker compose up --build`.",
            ],
        )

    py_entry = ""
    if "app/main.py" in tree:
        py_entry = "app.main:app"
    elif "backend/main.py" in tree:
        py_entry = "backend.main:app"
    elif "main.py" in tree:
        py_entry = "main:app"
    if py_entry and ("requirements.txt" in tree or stack_id in ("python-fastapi", "fullstack-py-node")):
        req_line = "COPY requirements.txt .\nRUN pip install --no-cache-dir -r requirements.txt\n" if "requirements.txt" in tree else ""
        return DeployResponseEnvelope(
            summary=f"Đóng gói chuẩn Python 3.12 FastAPI/Uvicorn (`{py_entry}`) cho {project_name} (0-token template).",
            stack_runtime="python-3.12-fastapi",
            start_command=f"uvicorn {py_entry} --host 0.0.0.0 --port 8000",
            dockerfile=(
                "FROM python:3.12-slim\n"
                "WORKDIR /app\n"
                f"{req_line}"
                "COPY . .\n"
                "EXPOSE 8000\n"
                f'CMD ["uvicorn", "{py_entry}", "--host", "0.0.0.0", "--port", "8000"]\n'
            ),
            compose_yaml=(
                "services:\n"
                "  app:\n"
                "    build: .\n"
                "    ports:\n"
                '      - "8000:8000"\n'
                "    volumes:\n"
                "      - ./:/app\n"
                "    restart: unless-stopped\n"
            ),
            env_example="PORT=8000\n",
            run_instructions=[
                "Chạy độc lập bằng Docker: `docker compose up --build` rồi mở `http://127.0.0.1:8000`.",
                f"Hoặc chạy trực tiếp bằng Python: `uvicorn {py_entry} --host 0.0.0.0 --port 8000`.",
            ],
        )

    if "package.json" in tree and stack_id == "node-react-vite":
        return DeployResponseEnvelope(
            summary=f"Đóng gói chuẩn Node.js 22 cho {project_name} (0-token template).",
            stack_runtime="node-22",
            start_command="PORT=8000 npm start",
            dockerfile=(
                "FROM node:22-alpine\n"
                "WORKDIR /app\n"
                "COPY package*.json ./\n"
                "RUN npm install --no-audit --no-fund\n"
                "COPY . .\n"
                "EXPOSE 8000\n"
                'ENV PORT=8000\n'
                'CMD ["npm", "start"]\n'
            ),
            compose_yaml=(
                "services:\n"
                "  app:\n"
                "    build: .\n"
                "    ports:\n"
                '      - "8000:8000"\n'
                "    restart: unless-stopped\n"
            ),
            env_example="PORT=8000\n",
            run_instructions=[
                "Chạy độc lập bằng Docker: `docker compose up --build` rồi mở `http://127.0.0.1:8000`.",
                "Hoặc chạy cục bộ: `npm install && PORT=8000 npm start`.",
            ],
        )

    return None
