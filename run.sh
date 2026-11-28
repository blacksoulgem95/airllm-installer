#!/usr/bin/env bash
# Run a script (or any Python arguments) inside the AirLLM venv.
# Example: ./run.sh smoke_test.py --model Qwen/Qwen3-0.6B
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV="${AIRLLM_VENV:-$DIR/venv}"
PY="$VENV/bin/python"

if [ ! -x "$PY" ]; then
    echo "Venvo non trovata in $VENV: esegui prima ./install.sh" >&2
    exit 1
fi

exec "$PY" "$@"
