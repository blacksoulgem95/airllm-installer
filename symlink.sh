#!/usr/bin/env bash
# Create a global `airllm-installer` command (symlink to the Python core).
# Usage: ./symlink.sh [--bin-dir DIR] [--add-path] [--remove] [--name NAME]
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CORE="$DIR/airllm_installer.py"
NAME="airllm-installer"
SHELL_NAME="airllm"
BIN_DIR="${AIRLLM_BIN_DIR:-$HOME/.local/bin}"
REMOVE=0
ADD_PATH=0
NO_SHELL=0

usage() {
    cat <<EOF
Usage: $0 [options]

  --bin-dir DIR       Directory where the commands are created (default: ~/.local/bin)
  --name NAME         Installer command name (default: airllm-installer)
  --shell-name NAME   Dedicated shell command name (default: airllm)
  --no-shell          Create only the installer command
  --add-path          Also add the directory to PATH in your shell config
  --remove            Remove both commands
  -h, --help          Show this help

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
        --shell-name)
            shift
            [ "$#" -gt 0 ] || { echo "--shell-name needs a value" >&2; exit 1; }
            SHELL_NAME="$1"
            ;;
        --no-shell) NO_SHELL=1 ;;
        --add-path) ADD_PATH=1 ;;
        --remove) REMOVE=1 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Unknown option: $1" >&2; usage; exit 1 ;;
    esac
    shift
done

mkdir -p "$BIN_DIR"
LINK="$BIN_DIR/$NAME"

SHELL_LINK="$BIN_DIR/$SHELL_NAME"

if [ "$REMOVE" -eq 1 ]; then
    rm -f "$LINK" "$SHELL_LINK"
    echo "Removed: $LINK"
    echo "Removed: $SHELL_LINK"
    exit 0
fi

if [ ! -f "$CORE" ]; then
    echo "Core non trovato: $CORE" >&2
    exit 1
fi

chmod +x "$CORE" "$DIR/airllm_shell.sh" "$DIR/airllm_tui.py"
if [ -e "$LINK" ] || [ -L "$LINK" ]; then
    rm -f "$LINK"
fi
ln -s "$CORE" "$LINK"
echo "Created: $LINK -> $CORE"

if [ "$NO_SHELL" -eq 0 ]; then
    SHELL_CORE="$DIR/airllm_shell.sh"
    if [ -e "$SHELL_LINK" ] || [ -L "$SHELL_LINK" ]; then
        rm -f "$SHELL_LINK"
    fi
    ln -s "$SHELL_CORE" "$SHELL_LINK"
    echo "Created: $SHELL_LINK -> $SHELL_CORE (dedicated venv shell + TUI)"
fi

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

echo "Try: $NAME help  |  $SHELL_NAME tui  |  $SHELL_NAME (interactive shell)"
