#!/usr/bin/env bash
# Show installed version, latest PyPI version and last check.
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="${AIRLLM_PYTHON:-python3}"
COMMAND="${1:-status}"
if [ "$#" -gt 0 ]; then
    shift
fi

exec "$PYTHON" "$DIR/airllm_installer.py" "$COMMAND" "$@"
