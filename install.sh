#!/usr/bin/env bash
# Install / repair AirLLM in a dedicated venv (Linux and macOS).
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="${AIRLLM_PYTHON:-python3}"
if ! command -v "$PYTHON" >/dev/null 2>&1; then
    PYTHON="python"
fi

exec "$PYTHON" "$DIR/airllm_installer.py" install "$@"
