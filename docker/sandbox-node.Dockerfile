FROM node:22-bookworm-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    curl \
    sqlite3 \
    python3 \
    && rm -rf /var/lib/apt/lists/*

# Pre-install lightweight JS/TS build & test tools for air-gapped Node/React/Vite verification.
RUN npm install -g --no-audit --no-fund \
    typescript \
    vite \
    vitest \
    esbuild

RUN groupmod -n sandbox node && usermod -l sandbox -d /home/sandbox -m node && mkdir -p /workspaces && chown 1000:1000 /workspaces
USER sandbox
WORKDIR /workspaces
