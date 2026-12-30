FROM node:22-bookworm-slim
ARG CLI_PACKAGE=@anthropic-ai/claude-code@2.1.358
RUN apt-get update && apt-get install -y --no-install-recommends python3 python3-venv git ca-certificates && rm -rf /var/lib/apt/lists/*
RUN npm install -g "${CLI_PACKAGE}" && python3 -m venv /opt/worker && /opt/worker/bin/pip install --no-cache-dir fastapi uvicorn
WORKDIR /workspace
RUN mkdir -p /workspaces /home/node/.claude && chown -R node:node /workspace /workspaces /home/node
RUN git config --system --add safe.directory '*'
COPY docker/worker.py /opt/worker.py
USER node
ENV HOME=/home/node TERM=xterm-256color NO_COLOR=1
CMD ["/opt/worker/bin/uvicorn", "worker:app", "--app-dir", "/opt", "--host", "0.0.0.0", "--port", "8090"]
