FROM python:3.12-slim

ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    curl \
    sqlite3 \
    nodejs \
    npm \
    && rm -rf /var/lib/apt/lists/*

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
    beautifulsoup4 \
    playwright

RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 \
    && playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/* \
    && chmod -R a+rX /ms-playwright

COPY docker/qa_browser_audit.py /opt/qa_browser_audit.py
RUN useradd -m -u 1000 sandbox && mkdir -p /workspaces && chown sandbox:sandbox /workspaces

USER sandbox
WORKDIR /workspaces
