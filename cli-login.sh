#!/bin/bash
set -euo pipefail
TASK_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
export PATH="$TASK_ROOT/tools/node/bin:$PATH"
case "${1:-}" in
  codex)
    if [[ -x "$TASK_ROOT/tools/codex/codex-x86_64-unknown-linux-musl" ]]; then
      exec "$TASK_ROOT/tools/codex/codex-x86_64-unknown-linux-musl" login
    fi
    exec codex login ;;
  antigravity) exec agy ;;
  *) echo 'Usage: bash cli-login.sh codex|antigravity'; exit 1 ;;
esac
