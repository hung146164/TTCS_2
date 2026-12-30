FROM python:3.12-slim
ARG TARGETARCH
ENV TARGETARCH=${TARGETARCH}
RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    ca-certificates \
    ripgrep \
    sqlite3 \
    nodejs \
    npm \
    && rm -rf /var/lib/apt/lists/* \
    && git config --system --add safe.directory '*'
COPY docker/antigravity-release.json docker/install-antigravity.py /tmp/
RUN python /tmp/install-antigravity.py && rm /tmp/install-antigravity.py /tmp/antigravity-release.json
RUN python -m venv /opt/worker && /opt/worker/bin/pip install --no-cache-dir fastapi uvicorn
# Pre-install standard web/test runtime in system python so Agentic CLI Coding can run pytest & compileall interactively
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
    openpyxl \
    pillow \
    pyyaml \
    beautifulsoup4 \
    flask \
    requests
RUN useradd --create-home --uid 1000 --shell /bin/bash node \
    && mkdir -p /workspace /workspaces /home/node/.gemini \
    && chown -R node:node /workspace /workspaces /home/node
COPY docker/worker.py /opt/worker.py
WORKDIR /workspace
USER node
ENV HOME=/home/node TERM=xterm-256color NO_COLOR=1
CMD ["/opt/worker/bin/uvicorn", "worker:app", "--app-dir", "/opt", "--host", "0.0.0.0", "--port", "8090"]
