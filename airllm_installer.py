#!/usr/bin/env python3
"""AirLLM installer / updater (cross-platform core).

Idempotent: creates a venv, installs AirLLM + dependencies, verifies the
installation, checks PyPI for a newer release and can upgrade in place.
Used by install.sh / update.sh (Linux, macOS) and install.ps1 / update.ps1
(Windows) so all platforms share exactly the same logic.

Exit codes: 0 = ok, 1 = error, 10 = update available (only for `check`).
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import urllib.request
from contextlib import suppress
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE_FILE = HERE / "state.json"
LOG_FILE = HERE / "installer.log"
PYPI_URL = "https://pypi.org/pypi/airllm/json"
PACKAGE = "airllm"

# Mirrors the Requires-Dist metadata of airllm on PyPI (v4.x).
CORE_REQUIREMENTS = [
    "tqdm",
    "accelerate>=1.0",
    "transformers>=4.49,<6",
    "safetensors",
    "huggingface-hub",
    "scipy",
    "sentencepiece",
]
TORCH_REQUIREMENT = "torch>=2.4"

# Management TUI + OpenAI-compatible API (installed with every AirLLM install).
TOOL_REQUIREMENTS = [
    "textual>=8.2,<9",
    "fastapi>=0.115",
    "uvicorn>=0.30",
    "httpx>=0.27",
]

TORCH_INDEXES = {
    "auto": None,
    "cpu": "https://download.pytorch.org/whl/cpu",
    "cu118": "https://download.pytorch.org/whl/cu118",
    "cu124": "https://download.pytorch.org/whl/cu124",
    "cu126": "https://download.pytorch.org/whl/cu126",
    "cu128": "https://download.pytorch.org/whl/cu128",
    "cu130": "https://download.pytorch.org/whl/cu130",
}

VERIFY_CODE = r'''
import importlib.metadata as md
import sys
import airllm
import torch
import transformers

print("python=" + sys.version.split()[0])
print("airllm=" + md.version("airllm"))
print("torch=" + md.version("torch"))
print("transformers=" + md.version("transformers"))
print("cuda_available=" + str(torch.cuda.is_available()))
if hasattr(torch.backends, "mps"):
    print("mps_available=" + str(torch.backends.mps.is_available()))
print("airllm_module=" + airllm.__file__)
for tool in ("textual", "fastapi", "uvicorn", "httpx"):
    try:
        print(tool + "=" + md.version(tool))
    except Exception:
        print(tool + "=MISSING")
        sys.exit(2)
'''


# --------------------------------------------------------------------------
# utilities
# --------------------------------------------------------------------------
def log(message: str = "") -> None:
    line = str(message)
    print(line, flush=True)
    try:
        with LOG_FILE.open("a", encoding="utf-8") as handle:
            handle.write(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {line}\n")
    except OSError:
        pass


def run(
    command: list[str], *, check: bool = True, capture: bool = False, log_output: bool = True
) -> subprocess.CompletedProcess:
    log("$ " + " ".join(str(c) for c in command))
    result = subprocess.run(
        [str(c) for c in command],
        text=True,
        capture_output=capture,
        check=False,
    )
    if capture and log_output:
        if result.stdout:
            log(result.stdout.rstrip())
        if result.stderr:
            log(result.stderr.rstrip())
    if check and result.returncode != 0:
        raise RuntimeError(
            f"Comando fallito ({result.returncode}): {' '.join(str(c) for c in command)}"
        )
    return result


def load_config() -> dict[str, str]:
    """Read optional KEY=VALUE pairs from .env next to the scripts."""
    config: dict[str, str] = {}
    env_file = HERE / ".env"
    if env_file.exists():
        for raw in env_file.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            config[key.strip()] = value.strip().strip('"').strip("'")
    return config


def option(args: argparse.Namespace, name: str, env_name: str, default: str) -> str:
    value = getattr(args, name, None)
    if value not in (None, ""):
        return str(value)
    return os.environ.get(env_name) or load_config().get(env_name) or default


def venv_python(venv: Path) -> Path:
    if os.name == "nt":
        return venv / "Scripts" / "python.exe"
    return venv / "bin" / "python"


def prepare_library_paths(venv: Path | None = None) -> None:
    """Expose pip-installed CUDA libraries (cuDNN, cuBLAS, ...) to torch on Linux.

    Some torch wheels do not embed an RPATH for the ``nvidia-*`` packages, so
    ``torch.cuda.is_available()`` succeeds but the first real CUDA operation
    aborts with ``Cannot load symbol cudnnGetVersion``.
    """
    if platform.system() != "Linux":
        return
    venv = venv or (HERE / "venv")
    candidates = sorted((venv / "lib").glob("python*/site-packages/nvidia/*/lib"))
    additions = [str(path) for path in candidates if path.is_dir()]
    if not additions:
        return
    current = os.environ.get("LD_LIBRARY_PATH", "")
    existing = [part for part in current.split(":") if part]
    os.environ["LD_LIBRARY_PATH"] = ":".join(
        additions + [part for part in existing if part not in additions]
    )

    # The dynamic linker reads LD_LIBRARY_PATH once at process start, so changing
    # it at runtime is not enough: explicitly preload the libraries torch asks for.
    with suppress(ImportError):
        import torch  # noqa: F401  (only present inside the managed venv)

        patterns = ("libcudnn*.so*", "libcublas*.so*", "libcudart*.so*", "libnccl*.so*")
        for directory in candidates:
            for pattern in patterns:
                for library in sorted(directory.glob(pattern)):
                    with suppress(OSError):
                        ctypes.CDLL(str(library), mode=ctypes.RTLD_GLOBAL)


def pip(
    venv: Path,
    *arguments: str,
    check: bool = True,
    capture: bool = False,
    log_output: bool = True,
) -> subprocess.CompletedProcess:
    return run(
        [venv_python(venv), "-m", "pip", *arguments],
        check=check,
        capture=capture,
        log_output=log_output,
    )


def version_tuple(version: str) -> tuple[int, ...]:
    parts = re.findall(r"\d+", version)
    return tuple(int(p) for p in parts[:4]) or (0,)


def installed_version(venv: Path) -> str | None:
    # Silent probe: a missing distribution is expected on the first run.
    result = subprocess.run(
        [str(venv_python(venv)), "-c", "import importlib.metadata as m; print(m.version('airllm'))"],
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode == 0:
        return result.stdout.strip().splitlines()[-1].strip()
    return None


def latest_version(timeout: int = 20) -> str | None:
    try:
        with urllib.request.urlopen(PYPI_URL, timeout=timeout) as response:
            data = json.load(response)
        return data["info"]["version"]
    except Exception as exc:  # network, proxy, PyPI hiccup
        log(f"Impossibile contattare PyPI: {exc}")
        return None


def write_state(data: dict) -> None:
    payload = {"updated_at": datetime.now(timezone.utc).isoformat(), **data}
    STATE_FILE.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def read_state() -> dict:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pass
    return {}


def ensure_venv(venv: Path, bootstrap_python: str) -> None:
    """Create the venv; if stdlib venv is unavailable, bootstrap virtualenv."""
    if venv_python(venv).exists():
        log(f"Venvo già presente: {venv}")
        return
    log(f"Creazione venv: {venv}")
    result = run([bootstrap_python, "-m", "venv", str(venv)], check=False)
    if result.returncode != 0:
        log("venv standard non disponibile: provo con virtualenv")
        run([bootstrap_python, "-m", "pip", "install", "--user", "virtualenv"])
        run([bootstrap_python, "-m", "virtualenv", str(venv)])
    if not venv_python(venv).exists():
        raise RuntimeError(f"Python non trovato dentro {venv}")


def install_extras(venv: Path, extras: list[str]) -> None:
    """Optional acceleration / model-format dependencies."""
    system = platform.system()
    packages: list[str] = []
    for extra in extras:
        extra = extra.strip().lower()
        if extra in ("compression", "bitsandbytes"):
            if system == "Darwin":
                log("bitsandbytes richiede CUDA: salto su macOS")
            else:
                packages.append("bitsandbytes")
        elif extra in ("flash-attn", "flash_attn"):
            if system == "Darwin":
                log("flash-attn richiede CUDA: salto su macOS")
            else:
                packages.append("flash-attn")
        elif extra in ("compressed-tensors", "compressed_tensors"):
            packages.append("compressed-tensors")
        elif extra == "mlx":
            if system == "Darwin":
                packages += ["mlx", "mlx-lm"]
            else:
                log("mlx è disponibile solo su macOS Apple Silicon: salto")
        elif extra:
            log(f"Extra sconosciuto, ignorato: {extra}")
    if packages:
        log("Installazione extra: " + ", ".join(packages))
        pip(venv, "install", "--upgrade", *packages)


def install_all(venv: Path, args: argparse.Namespace) -> None:
    torch_variant = option(args, "torch", "AIRLLM_TORCH", "auto").lower()
    if torch_variant not in TORCH_INDEXES:
        raise RuntimeError(
            f"Variante torch non valida: {torch_variant}. Valori: {', '.join(TORCH_INDEXES)}"
        )

    version = option(args, "version", "AIRLLM_VERSION", "latest")
    extras = option(args, "extras", "AIRLLM_EXTRAS", "")
    extras_list = [e for e in extras.replace(";", ",").split(",") if e.strip()]

    log("Aggiornamento pip / setuptools / wheel")
    pip(venv, "install", "--upgrade", "pip", "setuptools", "wheel")

    if torch_variant == "auto":
        log("Installazione dipendenze core (torch da PyPI, auto rilevamento GPU/CPU)")
        pip(venv, "install", "--upgrade", TORCH_REQUIREMENT, *CORE_REQUIREMENTS)
    else:
        log(f"Installazione torch da index {torch_variant}")
        pip(venv, "install", "--upgrade", "--index-url", TORCH_INDEXES[torch_variant], TORCH_REQUIREMENT)
        log("Installazione dipendenze core")
        pip(venv, "install", "--upgrade", *CORE_REQUIREMENTS)

    log("Installazione TUI (Textual) e server API OpenAI-compatible")
    pip(venv, "install", "--upgrade", *TOOL_REQUIREMENTS)

    target = f"{PACKAGE}=={version}" if version not in ("latest", "") else PACKAGE
    log(f"Installazione di {target}")
    pip(venv, "install", "--upgrade", target)
    install_extras(venv, extras_list)


def verify(venv: Path) -> bool:
    log("Verifica import e dipendenze")
    result = run([venv_python(venv), "-c", VERIFY_CODE], check=False, capture=True)
    check = pip(venv, "check", check=False, capture=True, log_output=False)
    if check.stdout.strip():
        log(check.stdout.rstrip())
    ok = result.returncode == 0 and check.returncode == 0
    log("Verifica: " + ("OK" if ok else "FALLITA"))
    return ok


def heal(venv: Path, args: argparse.Namespace) -> None:
    """Reinstall dependencies when imports or pip's consistency check fail."""
    if verify(venv):
        return
    log("Installazione danneggiata o incompleta: riparazione automatica")
    install_all(venv, args)
    if not verify(venv):
        raise RuntimeError("La riparazione automatica non ha risolto il problema")


# --------------------------------------------------------------------------
# commands
# --------------------------------------------------------------------------
def cmd_install(args: argparse.Namespace) -> int:
    venv = Path(option(args, "venv", "AIRLLM_VENV", str(HERE / "venv"))).expanduser().resolve()
    bootstrap = option(args, "bootstrap_python", "AIRLLM_PYTHON", sys.executable)
    force = bool(getattr(args, "force", False))
    version = option(args, "version", "AIRLLM_VERSION", "latest")

    ensure_venv(venv, bootstrap)
    current = installed_version(venv)
    available = latest_version() if version in ("latest", "") else version
    target = version if version not in ("latest", "") else (available or current)

    if current and target and version_tuple(current) >= version_tuple(target) and not force:
        log(f"AirLLM {current} già installato e aggiornato")
    else:
        log(f"Installazione/aggiornamento: {current or 'nessuna versione'} -> {target or 'latest'}")
        install_all(venv, args)

    heal(venv, args)
    final_version = installed_version(venv)
    write_state(
        {
            "installed_version": final_version,
            "requested_version": version,
            "latest_known_version": available,
            "venv": str(venv),
            "python": str(venv_python(venv)),
            "platform": platform.platform(),
            "torch": option(args, "torch", "AIRLLM_TORCH", "auto"),
            "extras": option(args, "extras", "AIRLLM_EXTRAS", ""),
            "status": "ok",
        }
    )
    log(f"Pronto. AirLLM {final_version} in {venv}")
    log(f"Attiva con: source {venv}/bin/activate  (Linux/macOS)  oppure  {venv}\\Scripts\\activate  (Windows)")
    return 0


def cmd_update(args: argparse.Namespace) -> int:
    setattr(args, "force", False)
    current_venv = Path(option(args, "venv", "AIRLLM_VENV", str(HERE / "venv"))).expanduser().resolve()
    current = installed_version(current_venv) if venv_python(current_venv).exists() else None
    available = latest_version()
    if available and current and version_tuple(current) >= version_tuple(available):
        log(f"Già aggiornato: {current} (latest PyPI: {available})")
    elif available:
        log(f"Aggiornamento disponibile: {current or 'non installato'} -> {available}")
    else:
        log("PyPI non raggiungibile: procedo con controllo integrità")
    return cmd_install(args)


def cmd_check(args: argparse.Namespace) -> int:
    venv = Path(option(args, "venv", "AIRLLM_VENV", str(HERE / "venv"))).expanduser().resolve()
    current = installed_version(venv) if venv_python(venv).exists() else None
    available = latest_version()
    if not available:
        log("Controllo non riuscito (rete non disponibile)")
        return 1
    if not current:
        log(f"AirLLM non installato. Latest: {available}")
        return 10
    if version_tuple(current) < version_tuple(available):
        log(f"Aggiornamento disponibile: {current} -> {available}")
        return 10
    log(f"Aggiornato: {current}")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    venv = Path(option(args, "venv", "AIRLLM_VENV", str(HERE / "venv"))).expanduser().resolve()
    state = read_state()
    current = installed_version(venv) if venv_python(venv).exists() else None
    available = latest_version()
    log(f"Piattaforma        : {platform.system()} {platform.release()}")
    log(f"Venv               : {venv} ({'presente' if venv_python(venv).exists() else 'assente'})")
    log(f"Versione installata: {current or 'n/a'}")
    log(f"Ultima su PyPI     : {available or 'n/a'}")
    log(f"Ultima verifica    : {state.get('updated_at', 'n/a')}")
    log(f"Stato registrato   : {state.get('status', 'n/a')}")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    venv = Path(option(args, "venv", "AIRLLM_VENV", str(HERE / "venv"))).expanduser().resolve()
    return 0 if verify(venv) else 1


def cmd_smoketest(args: argparse.Namespace) -> int:
    """Run smoke_test.py inside the venv (extra args are forwarded to it)."""
    venv = Path(option(args, "venv", "AIRLLM_VENV", str(HERE / "venv"))).expanduser().resolve()
    script = HERE / "smoke_test.py"
    if not script.exists():
        log(f"ERRORE: {script} non trovato")
        return 1
    if not venv_python(venv).exists():
        log(f"ERRORE: venv non trovata in {venv}; esegui prima 'install'")
        return 1
    return run(
        [venv_python(venv), str(script), *getattr(args, "rest", [])],
        check=False,
        capture=True,
    ).returncode


def cmd_run(args: argparse.Namespace) -> int:
    """Run arbitrary Python code/args inside the venv."""
    venv = Path(option(args, "venv", "AIRLLM_VENV", str(HERE / "venv"))).expanduser().resolve()
    if not venv_python(venv).exists():
        log(f"ERRORE: venv non trovata in {venv}; esegui prima 'install'")
        return 1
    return run([venv_python(venv), *getattr(args, "rest", [])], check=False).returncode


def cmd_doctor(args: argparse.Namespace) -> int:
    """Dependency check + smoke test in one shot."""
    first = cmd_verify(args)
    second = cmd_smoketest(args)
    return first or second


def cmd_serve(args: argparse.Namespace) -> int:
    """Run the OpenAI-compatible API server inside the venv."""
    venv = Path(option(args, "venv", "AIRLLM_VENV", str(HERE / "venv"))).expanduser().resolve()
    script = HERE / "airllm_server.py"
    if not script.exists():
        log(f"ERRORE: {script} non trovato")
        return 1
    if not venv_python(venv).exists():
        log(f"ERRORE: venv non trovata in {venv}; esegui prima 'install'")
        return 1
    return run([venv_python(venv), str(script), *getattr(args, "rest", [])], check=False).returncode


def cmd_models(args: argparse.Namespace) -> int:
    """Discover / install / remove models via the shared model manager."""
    venv = Path(option(args, "venv", "AIRLLM_VENV", str(HERE / "venv"))).expanduser().resolve()
    script = HERE / "airllm_models.py"
    if not script.exists():
        log(f"ERRORE: {script} non trovato")
        return 1
    python = venv_python(venv) if venv_python(venv).exists() else Path(sys.executable)
    return run([python, str(script), *getattr(args, "rest", [])], check=False).returncode


def cmd_uninstall(args: argparse.Namespace) -> int:
    venv = Path(option(args, "venv", "AIRLLM_VENV", str(HERE / "venv"))).expanduser().resolve()
    if not getattr(args, "yes", False):
        answer = input(f"Rimuovere {venv} e state.json? [y/N] ")
        if answer.strip().lower() not in ("y", "yes", "s", "si"):
            log("Annullato")
            return 0
    if venv.exists():
        shutil.rmtree(venv)
        log(f"Rimosso {venv}")
    if STATE_FILE.exists():
        STATE_FILE.unlink()
        log("Rimosso state.json")
    return 0


def cmd_schedule(args: argparse.Namespace) -> int:
    """Install a daily automatic update job (Linux/systemd, macOS/launchd)."""
    system = platform.system()
    if system == "Linux" and shutil.which("systemctl"):
        unit_dir = Path.home() / ".config" / "systemd" / "user"
        unit_dir.mkdir(parents=True, exist_ok=True)
        service = unit_dir / "airllm-update.service"
        timer = unit_dir / "airllm-update.timer"
        python = sys.executable
        service.write_text(
            "[Unit]\nDescription=AirLLM automatic update\n\n[Service]\nType=oneshot\n"
            f"ExecStart={python} {HERE / 'airllm_installer.py'} update\n\n",
            encoding="utf-8",
        )
        timer.write_text(
            "[Unit]\nDescription=Daily AirLLM update check\n\n[Timer]\n"
            "OnCalendar=daily\nPersistent=true\n\n[Install]\nWantedBy=timers.target\n",
            encoding="utf-8",
        )
        run(["systemctl", "--user", "daemon-reload"], check=False)
        result = run(["systemctl", "--user", "enable", "--now", "airllm-update.timer"], check=False)
        log("Timer systemd attivo" if result.returncode == 0 else "Timer creato, abilitazione manuale richiesta")
        return 0
    if system == "Darwin":
        agent_dir = Path.home() / "Library" / "LaunchAgents"
        agent_dir.mkdir(parents=True, exist_ok=True)
        plist = agent_dir / "com.airllm.installer.update.plist"
        plist.write_text(
            "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
            "<!DOCTYPE plist PUBLIC \"-//Apple//DTD PLIST 1.0//EN\" "
            "\"http://www.apple.com/DTDs/PropertyList-1.0.dtd\">\n"
            "<plist version=\"1.0\"><dict>\n"
            "  <key>Label</key><string>com.airllm.installer.update</string>\n"
            f"  <key>ProgramArguments</key><array><string>{sys.executable}</string>"
            f"<string>{HERE / 'airllm_installer.py'}</string><string>update</string></array>\n"
            "  <key>StartInterval</key><integer>86400</integer>\n"
            "  <key>RunAtLoad</key><true/>\n"
            "</dict></plist>\n",
            encoding="utf-8",
        )
        run(["launchctl", "unload", str(plist)], check=False)
        result = run(["launchctl", "load", str(plist)], check=False)
        log("LaunchAgent attivo" if result.returncode == 0 else "LaunchAgent creato, caricamento manuale richiesto")
        return 0
    log("Scheduling automatico non supportato dal core: su Windows usa update.ps1 -Schedule")
    return 1


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="airllm-installer",
        description="Installer / updater di AirLLM con venv",
        epilog=(
            "Subcomandi: install, update, check, status, verify, smoketest, run, "
            "doctor, models, serve, tui, uninstall, schedule, help. "
            "Le opzioni globali vanno prima del subcomando; gli argomenti dopo "
            "'smoketest', 'run', 'models' o 'serve' sono inoltrati alla venv."
        ),
    )
    parser.add_argument(
        "command",
        nargs="?",
        default="install",
        choices=[
            "install", "update", "check", "status", "verify", "smoketest", "smoke",
            "test", "run", "doctor", "models", "serve", "tui", "uninstall",
            "schedule", "help",
        ],
    )
    parser.add_argument("--venv", help="Percorso della venv (default: ./venv)")
    parser.add_argument("--bootstrap-python", help="Python usato per creare la venv")
    parser.add_argument("--version", help="Versione da installare o 'latest' (default: latest)")
    parser.add_argument("--torch", help=f"Variante torch: {', '.join(TORCH_INDEXES)}")
    parser.add_argument("--extras", help="Extra separati da virgola: bitsandbytes,flash-attn,compressed-tensors,mlx")
    parser.add_argument("--force", action="store_true", help="Forza reinstallazione")
    parser.add_argument("--yes", action="store_true", help="Non chiedere conferma (uninstall)")
    parser.add_argument("rest", nargs=argparse.REMAINDER, help=argparse.SUPPRESS)
    return parser


def dispatch(argv: list[str] | None = None) -> int:
    """Parse and execute a command; reusable by the TUI and other frontends."""
    parser = build_parser()
    args = parser.parse_args(argv)
    prepare_library_paths(
        Path(option(args, "venv", "AIRLLM_VENV", str(HERE / "venv"))).expanduser().resolve()
    )
    if args.command == "help":
        parser.print_help()
        return 0
    if args.command == "tui":
        return cmd_tui(args)
    commands = {
        "install": cmd_install,
        "update": cmd_update,
        "check": cmd_check,
        "status": cmd_status,
        "verify": cmd_verify,
        "smoketest": cmd_smoketest,
        "smoke": cmd_smoketest,
        "test": cmd_smoketest,
        "run": cmd_run,
        "doctor": cmd_doctor,
        "models": cmd_models,
        "serve": cmd_serve,
        "uninstall": cmd_uninstall,
        "schedule": cmd_schedule,
    }
    try:
        return commands[args.command](args)
    except (RuntimeError, OSError, ValueError) as exc:
        log(f"ERRORE: {exc}")
        return 1


def cmd_tui(args: argparse.Namespace) -> int:
    """Launch the management TUI using the venv interpreter."""
    import subprocess

    venv = Path(option(args, "venv", "AIRLLM_VENV", str(HERE / "venv"))).expanduser().resolve()
    tui_script = HERE / "airllm_tui.py"
    python = venv_python(venv) if venv_python(venv).exists() else Path(sys.executable)
    return subprocess.run([str(python), str(tui_script), *getattr(args, "rest", [])], check=False).returncode


def main() -> int:
    return dispatch()


if __name__ == "__main__":
    sys.exit(main())
