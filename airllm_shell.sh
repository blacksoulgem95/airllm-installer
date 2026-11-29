#!/usr/bin/env bash
# `airllm` alias target: a dedicated shell with the AirLLM venv activated.
#   airllm              -> interactive (airllm) shell
#   airllm tui          -> management TUI
#   airllm python ...   -> run a command inside the venv
set -euo pipefail

# Resolve symlinks so the script works when invoked through `~/.local/bin/airllm`.
SOURCE="${BASH_SOURCE[0]}"
while [ -L "$SOURCE" ]; do
    LINK_DIR="$(cd -P "$(dirname "$SOURCE")" && pwd)"
    SOURCE="$(readlink "$SOURCE")"
    case "$SOURCE" in
        /*) ;;
        *) SOURCE="$LINK_DIR/$SOURCE" ;;
    esac
done
DIR="$(cd -P "$(dirname "$SOURCE")" && pwd)"
VENV="${AIRLLM_VENV:-$DIR/venv}"
ACTIVATE="$VENV/bin/activate"

if [ ! -f "$ACTIVATE" ]; then
    echo "Venvo non trovata in $VENV. Esegui prima: $DIR/install.sh" >&2
    exit 1
fi

CACHE_DIR="${XDG_CACHE_HOME:-$HOME/.cache}/airllm"
mkdir -p "$CACHE_DIR"

cat > "$CACHE_DIR/shellrc.bash" <<EOF
[ -f "$HOME/.bashrc" ] && . "$HOME/.bashrc" || true
. "$ACTIVATE"
for __d in "$VENV"/lib/python*/site-packages/nvidia/*/lib; do
    [ -d "\$__d" ] && export LD_LIBRARY_PATH="\$__d\${LD_LIBRARY_PATH:+:\$LD_LIBRARY_PATH}"
done
export AIRLLM_HOME="$DIR"
export PS1="(airllm) \u@\h:\w\$ "
alias ai="airllm-installer"
alias ait="airllm tui"
echo "AirLLM shell ready (python: \$(command -v python))"
EOF

cat > "$CACHE_DIR/.zshrc" <<EOF
[ -f "$HOME/.zshrc" ] && . "$HOME/.zshrc" || true
. "$ACTIVATE"
for __d in "$VENV"/lib/python*/site-packages/nvidia/*/lib; do
    [ -d "\$__d" ] && export LD_LIBRARY_PATH="\$__d\${LD_LIBRARY_PATH:+:\$LD_LIBRARY_PATH}"
done
export AIRLLM_HOME="$DIR"
export PS1="(airllm) %n@%m:%~%# "
alias ai="airllm-installer"
alias ait="airllm tui"
echo "AirLLM shell ready (python: \$(command -v python))"
EOF

# Activate in this process too, so `airllm <command>` works.
# shellcheck disable=SC1090
. "$ACTIVATE"
export AIRLLM_HOME="$DIR"
for __d in "$VENV"/lib/python*/site-packages/nvidia/*/lib; do
    [ -d "$__d" ] && export LD_LIBRARY_PATH="$__d${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
done

if [ "$#" -gt 0 ]; then
    case "${1:-}" in
        tui)
            shift
            exec "$VENV/bin/python" "$DIR/airllm_tui.py" "$@"
            ;;
        chat)
            shift
            exec "$VENV/bin/python" "$DIR/airllm_tui.py" --tab chat "$@"
            ;;
        serve|models|install|update|check|status|verify|smoketest|smoke|test|doctor|schedule|uninstall)
            exec "$VENV/bin/python" "$DIR/airllm_installer.py" "$@"
            ;;
        *)
            exec "$@"
            ;;
    esac
fi

case "${SHELL##*/}" in
    bash) exec bash --rcfile "$CACHE_DIR/shellrc.bash" -i ;;
    zsh) ZDOTDIR="$CACHE_DIR" exec zsh -i ;;
    *) exec "${SHELL:-/bin/sh}" -i ;;
esac
