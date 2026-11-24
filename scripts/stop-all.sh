#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
# Dynamic workers and sandbox preview containers are not Compose services. Stop only owned labels.
mapfile -t worker_ids < <(docker ps -q --filter 'label=ai-orchestrator.managed')
if ((${#worker_ids[@]})); then
  docker stop "${worker_ids[@]}"
fi
mapfile -t sandbox_ids < <(docker ps -q --filter 'label=ai-orchestrator.sandbox')
if ((${#sandbox_ids[@]})); then
  docker stop "${sandbox_ids[@]}"
fi
docker compose --profile images stop
