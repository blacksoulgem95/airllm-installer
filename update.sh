#!/usr/bin/env bash
# Check PyPI and upgrade AirLLM (and its dependencies) in place.
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="${AIRLLM_PYTHON:-python3}"
if ! command -v "$PYTHON" >/dev/null 2>&1; then
    PYTHON="python"
fi

exec "$PYTHON" "$DIR/airllm_installer.py" update "$@"
