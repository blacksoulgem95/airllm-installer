#!/usr/bin/env bash
# Create a global `airllm-installer` command (symlink to the Python core).
# Usage: ./symlink.sh [--bin-dir DIR] [--add-path] [--remove] [--name NAME]
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CORE="$DIR/airllm_installer.py"
NAME="airllm-installer"
BIN_DIR="${AIRLLM_BIN_DIR:-$HOME/.local/bin}"
REMOVE=0
ADD_PATH=0

usage() {
    cat <<EOF
Usage: $0 [options]

  --bin-dir DIR   Directory where the command is created (default: ~/.local/bin)
  --name NAME     Command name (default: airllm-installer)
  --add-path      Also add the directory to PATH in your shell config
  --remove        Remove the command
  -h, --help      Show this help

Environment: AIRLLM_BIN_DIR overrides the default directory.
EOF
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --bin-dir)
            shift
            [ "$#" -gt 0 ] || { echo "--bin-dir needs a value" >&2; exit 1; }
            BIN_DIR="$1"
            ;;
        --name)
            shift
            [ "$#" -gt 0 ] || { echo "--name needs a value" >&2; exit 1; }
            NAME="$1"
            ;;
        --add-path) ADD_PATH=1 ;;
        --remove) REMOVE=1 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Unknown option: $1" >&2; usage; exit 1 ;;
    esac
    shift
done

mkdir -p "$BIN_DIR"
LINK="$BIN_DIR/$NAME"

if [ "$REMOVE" -eq 1 ]; then
    rm -f "$LINK"
    echo "Removed: $LINK"
    exit 0
fi

if [ ! -f "$CORE" ]; then
    echo "Core non trovato: $CORE" >&2
    exit 1
fi

chmod +x "$CORE"
if [ -e "$LINK" ] || [ -L "$LINK" ]; then
    rm -f "$LINK"
fi
ln -s "$CORE" "$LINK"
echo "Created: $LINK -> $CORE"

case ":$PATH:" in
    *":$BIN_DIR:"*) echo "Directory already in PATH." ;;
    *)
        if [ "$ADD_PATH" -eq 1 ]; then
            case "${SHELL##*/}" in
                bash)
                    RC="$HOME/.bashrc"
                    touch "$RC"
                    grep -Fq "$BIN_DIR" "$RC" || printf '\nexport PATH="%s:$PATH"  # added by airllm-installer\n' "$BIN_DIR" >> "$RC"
                    echo "Added $BIN_DIR to $RC (restart the shell or run: source $RC)"
                    ;;
                zsh)
                    RC="$HOME/.zshrc"
                    touch "$RC"
                    grep -Fq "$BIN_DIR" "$RC" || printf '\nexport PATH="%s:$PATH"  # added by airllm-installer\n' "$BIN_DIR" >> "$RC"
                    echo "Added $BIN_DIR to $RC (restart the shell or run: source $RC)"
                    ;;
                fish)
                    RC="$HOME/.config/fish/conf.d/airllm-installer.fish"
                    mkdir -p "$(dirname "$RC")"
                    printf 'set -gx PATH "%s" $PATH\n' "$BIN_DIR" > "$RC"
                    echo "Added $BIN_DIR to $RC"
                    ;;
                *)
                    echo "Add this to your shell config: export PATH=\"$BIN_DIR:\$PATH\""
                    ;;
            esac
            export PATH="$BIN_DIR:$PATH"
        else
            echo "Add this to your shell config: export PATH=\"$BIN_DIR:\$PATH\""
            echo "Or re-run with --add-path to do it automatically."
        fi
        ;;
esac

echo "Try: $NAME help"
