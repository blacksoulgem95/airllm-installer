#!/usr/bin/env python3
"""Text UI to manage AirLLM (curses when available, simple menu otherwise)."""

from __future__ import annotations

import argparse
import io
import os
import subprocess
import sys
from contextlib import redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import airllm_installer as installer  # noqa: E402

# (label, argv). argv=None opens the dedicated shell.
ACTIONS: list[tuple[str, list[str] | None]] = [
    ("Status / versions", ["status"]),
    ("Install or repair", ["install"]),
    ("Update to latest", ["update"]),
    ("Check for updates", ["check"]),
    ("Verify dependencies", ["verify"]),
    ("Smoke test", ["smoketest"]),
    ("Doctor (verify + smoke)", ["doctor"]),
    ("Enable auto-update schedule", ["schedule"]),
    ("Open dedicated airllm shell", None),
]

SHELL_REQUEST = 42


def run_command(argv: list[str]) -> tuple[str, int]:
    """Run a core command, capturing its output for display in the UI."""
    buffer = io.StringIO()
    try:
        with redirect_stdout(buffer):
            code = installer.dispatch(argv)
    except SystemExit as exc:
        code = int(exc.code or 0)
    except Exception as exc:  # pragma: no cover - defensive
        buffer.write(f"ERROR: {exc}\n")
        code = 1
    return buffer.getvalue(), code


def safe_add(stdscr, y: int, x: int, text: str) -> None:
    height, width = stdscr.getmaxyx()
    if y < 0 or y >= height or x < 0 or x >= width:
        return
    try:
        stdscr.addnstr(y, x, text, width - x - 1)
    except Exception:
        pass


def show_output(stdscr, title: str, text: str, code: int) -> None:
    stdscr.clear()
    height, width = stdscr.getmaxyx()
    safe_add(stdscr, 0, 0, f"=== {title} (exit {code}) ===")
    lines = text.splitlines() or ["(no output)"]
    visible = lines[: max(height - 3, 0)]
    for index, line in enumerate(visible):
        safe_add(stdscr, 2 + index, 0, line)
    if len(lines) > len(visible):
        safe_add(stdscr, height - 2, 0, f"... {len(lines) - len(visible)} more lines")
    safe_add(stdscr, height - 1, 0, "Press any key to continue")
    stdscr.refresh()
    stdscr.getch()


def curses_menu(stdscr) -> int:
    try:
        curses.curs_set(0)
    except Exception:
        pass
    stdscr.keypad(True)
    selected = 0

    while True:
        stdscr.clear()
        height, width = stdscr.getmaxyx()
        installed = installer.installed_version(
            Path(installer.option(argparse.Namespace(), "venv", "AIRLLM_VENV", str(HERE / "venv")))
            .expanduser()
            .resolve()
        ) or "not installed"
        safe_add(stdscr, 0, 0, f" AirLLM manager | installed: {installed} ")

        for index, (label, _) in enumerate(ACTIONS):
            marker = ">" if index == selected else " "
            safe_add(stdscr, 2 + index, 1, f"{marker} {index + 1:2d}. {label}")

        safe_add(stdscr, height - 1, 0, "Up/Down or j/k: move | Enter: run | q/Esc: quit")
        stdscr.refresh()
        key = stdscr.getch()

        if key in (ord("q"), 27):
            return 0
        if key in (curses.KEY_DOWN, ord("j")):
            selected = (selected + 1) % len(ACTIONS)
        elif key in (curses.KEY_UP, ord("k")):
            selected = (selected - 1) % len(ACTIONS)
        elif key in (10, 13):
            label, argv = ACTIONS[selected]
            if argv is None:
                return SHELL_REQUEST
            stdscr.clear()
            safe_add(stdscr, 0, 0, f"Running {label} ... please wait")
            stdscr.refresh()
            text, code = run_command(argv)
            show_output(stdscr, label, text, code)


def simple_menu() -> int:
    while True:
        print("\n=== AirLLM manager ===")
        for index, (label, _) in enumerate(ACTIONS):
            print(f" {index + 1:2d}. {label}")
        print("  0. Exit")
        try:
            raw = input("Select [0]: ").strip()
        except (EOFError, KeyboardInterrupt):
            return 0
        if raw in ("", "0", "q", "Q"):
            return 0
        if not raw.isdigit() or not (1 <= int(raw) <= len(ACTIONS)):
            print("Invalid choice.")
            continue
        label, argv = ACTIONS[int(raw) - 1]
        if argv is None:
            return SHELL_REQUEST
        print(f"--- {label} ---")
        text, code = run_command(argv)
        print(text)
        print(f"[exit {code}]")
        try:
            input("Press Enter to continue...")
        except EOFError:
            pass


def launch_shell() -> None:
    if os.name == "nt":
        script = HERE / "airllm_shell.ps1"
        subprocess.call(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)]
        )
    else:
        subprocess.call([str(HERE / "airllm_shell.sh")])


def main() -> int:
    parser = argparse.ArgumentParser(description="AirLLM management TUI")
    parser.add_argument("--simple", action="store_true", help="Force the line-based menu")
    args = parser.parse_args()

    use_curses = not args.simple and sys.stdin.isatty()
    if use_curses:
        try:
            import curses  # noqa: F401
        except ImportError:
            use_curses = False

    while True:
        if use_curses:
            try:
                import curses
                result = curses.wrapper(curses_menu)
            except Exception:
                use_curses = False
                result = simple_menu()
        else:
            result = simple_menu()

        if result == SHELL_REQUEST:
            launch_shell()
            continue
        return result


if __name__ == "__main__":
    sys.exit(main())
