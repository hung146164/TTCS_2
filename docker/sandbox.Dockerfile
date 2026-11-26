FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    curl \
    sqlite3 \
    nodejs \
    npm \
    && rm -rf /var/lib/apt/lists/*

# Pre-install common Python web/CLI/Excel/image/test stack so air-gapped (NetworkMode=none)
# verification and local previews work fast and reliably out of the box.
RUN pip install --no-cache-dir \
    fastapi \
    "uvicorn[standard]" \
    pydantic \
    sqlalchemy \
    aiosqlite \
    httpx \
    pytest \
    pytest-asyncio \
    jinja2 \
    python-multipart \
    flask \
    requests \
    openpyxl \
    pillow \
    pyyaml \
    beautifulsoup4

RUN useradd -m -u 1000 sandbox && mkdir -p /workspaces && chown sandbox:sandbox /workspaces
USER sandbox
WORKDIR /workspaces
