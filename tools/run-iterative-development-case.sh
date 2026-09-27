#!/usr/bin/env bash
set -euo pipefail
agent_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
export PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH="$agent_root/agent:$agent_root${PYTHONPATH:+:$PYTHONPATH}"
exec "${BB_DEV_PYTHON:-python3}" -m tools.iteration_controller "$@"
