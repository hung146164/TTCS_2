FROM python:3.12-slim
ARG TARGETARCH
ENV TARGETARCH=${TARGETARCH}
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates ripgrep && rm -rf /var/lib/apt/lists/*
COPY docker/antigravity-release.json docker/install-antigravity.py /tmp/
RUN python /tmp/install-antigravity.py && rm /tmp/install-antigravity.py /tmp/antigravity-release.json
RUN python -m venv /opt/worker && /opt/worker/bin/pip install --no-cache-dir fastapi uvicorn
RUN useradd --create-home --uid 1000 --shell /bin/bash node && mkdir -p /workspace /home/node/.gemini && chown -R node:node /workspace /home/node
COPY docker/worker.py /opt/worker.py
WORKDIR /workspace
USER node
ENV HOME=/home/node TERM=xterm-256color NO_COLOR=1
CMD ["/opt/worker/bin/uvicorn", "worker:app", "--app-dir", "/opt", "--host", "0.0.0.0", "--port", "8090"]
