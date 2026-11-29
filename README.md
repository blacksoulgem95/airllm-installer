# airllm-installer

Idempotent, self-updating installer for [AirLLM](https://github.com/lyogavin/airllm). It creates a dedicated virtual environment, installs all dependencies, verifies that imports work, and upgrades AirLLM whenever a new release appears on PyPI.

Native scripts for **Linux**, **macOS** and **Windows** all delegate to a single Python core, so their behaviour cannot drift apart.

## Features

- Creates `./venv` (configurable) using the available `python3` / `python`. If the stdlib `venv` module is missing, it bootstraps `virtualenv` automatically.
- Upgrades `pip`, `setuptools` and `wheel`.
- Installs the dependencies declared by AirLLM: `torch>=2.4`, `transformers>=4.49,<6`, `accelerate>=1.0`, `safetensors`, `huggingface-hub`, `scipy`, `sentencepiece`, `tqdm`.
- Installs `airllm` itself (latest PyPI release, or a pinned version).
- Optionally installs `bitsandbytes`, `flash-attn`, `compressed-tensors` (CUDA) and `mlx` / `mlx-lm` (Apple Silicon).
- Verifies the `airllm`, `torch` and `transformers` imports plus `pip check`; if anything is broken it **repairs the environment automatically** by reinstalling.
- Writes `state.json` with the installed version, latest PyPI version, venv path and last check timestamp.
- `update` checks PyPI and only upgrades when needed; `schedule` enables a daily automatic check.
- Ships a **Textual** TUI (dashboard, model manager, chat, server control, settings, logs).
- Includes an **OpenAI-compatible API** (`/v1/models`, `/v1/chat/completions` with SSE streaming) backed directly by AirLLM.

## Quick start

### Linux / macOS

```bash
git clone https://github.com/blacksoulgem95/airllm-installer.git
cd airllm-installer

./install.sh                 # install or repair
./update.sh                  # upgrade if a newer release exists
./status.sh                  # show versions and state
./run.sh smoke_test.py       # final health check
```

Manual activation: `source venv/bin/activate`.

### Windows (PowerShell)

```powershell
git clone https://github.com/blacksoulgem95/airllm-installer.git
cd airllm-installer

.\install.ps1                # or double-click install.bat
.\update.ps1
.\install.ps1 -Status
.\run.ps1 smoke_test.py
```

Manual activation: `.\venv\Scripts\Activate.ps1`. If PowerShell blocks scripts, run `powershell -ExecutionPolicy Bypass -File .\install.ps1`.

## Global commands: `airllm-installer` and `airllm`

Create two commands available from anywhere:

- `airllm-installer` — non-interactive subcommands (install, update, status, ...).
- `airllm` — a **dedicated shell** with the venv already activated, plus a Textual management TUI and an interactive chat.

```bash
# Linux / macOS
./symlink.sh              # creates ~/.local/bin/airllm-installer and ~/.local/bin/airllm
./symlink.sh --add-path   # also adds ~/.local/bin to PATH in your shell config
./symlink.sh --no-shell   # only create airllm-installer
```

```powershell
# Windows
.\symlink.ps1             # creates airllm-installer.cmd and airllm.cmd, adds the bin dir to user PATH
.\symlink.ps1 -NoShell    # only create airllm-installer
```

If `~/.local/bin` is not yet in your `PATH`, either re-run with `--add-path` or add it manually. Use `--remove` / `-Remove` on either platform to delete both commands.

### Dedicated `airllm` shell and TUI

```bash
airllm                    # interactive shell with prompt "(airllm)" and venv active
airllm tui                # full Textual management TUI
airllm chat               # open the TUI directly on the chat tab
airllm serve --model Qwen/Qwen3-0.6B   # start the OpenAI-compatible API
airllm models list        # list installed models
airllm python -V          # run any command inside the activated venv
airllm-installer tui      # same TUI via the installer command
```

The Textual TUI has six tabs: **Dashboard** (versions, install/update/verify/smoke/doctor), **Models** (search, install with AirLLM sharding, remove, activate), **Chat** (streaming client for the local API), **Server** (start/stop, health, live log), **Settings** (`.env` editor, auto-update, uninstall) and **Logs**. Long operations run in background workers so the UI never freezes. Inside the shell the aliases `ai` (`airllm-installer`) and `ait` (`airllm tui`) are available.

Available `airllm-installer` subcommands:

| Command | Description |
|---|---|
| `airllm-installer install` | Install or repair the venv and all dependencies |
| `airllm-installer update` | Check PyPI and upgrade when a new release exists |
| `airllm-installer status` | Show installed/latest versions and saved state |
| `airllm-installer check` | Exit `10` if an update is available (CI-friendly) |
| `airllm-installer verify` | Verify imports and `pip check` |
| `airllm-installer smoketest` | Run `smoke_test.py` inside the venv |
| `airllm-installer doctor` | `verify` + `smoketest` in one shot |
| `airllm-installer models ...` | List/search/install/remove models (`list`, `search`, `install`, `remove`, `paths`) |
| `airllm-installer serve ...` | Start the OpenAI-compatible API server |
| `airllm-installer tui` | Open the Textual management TUI |
| `airllm-installer run ...` | Run arbitrary Python arguments inside the venv |
| `airllm-installer schedule` | Enable the daily automatic update job |
| `airllm-installer uninstall --yes` | Remove venv and state |
| `airllm-installer help` | Show full help |

Examples:

```bash
airllm-installer smoketest --model Qwen/Qwen3-0.6B
airllm-installer --venv /custom/venv status
airllm-installer run -c "import torch; print(torch.cuda.is_available())"
```

Global options (`--venv`, `--version`, `--torch`, `--extras`, `--force`, `--yes`) must be placed **before** the subcommand; anything after `smoketest` or `run` is forwarded to the script/Python inside the venv. Aliases `smoke`, `test` and `help` are also available.

## OpenAI-compatible API

Start the server inside the managed venv (the model is downloaded and sharded on first use):

```bash
airllm-installer serve --model Qwen/Qwen3-0.6B --host 127.0.0.1 --port 8000
# or, from the dedicated shell:
airllm serve --model Qwen/Qwen3-0.6B
```

Endpoints:

| Method | Path | Description |
|---|---|---|
| `GET` | `/v1/models` (alias `/models`) | Model list: installed + catalog + live Hugging Face search. Supports `?search=` and `?installed_only=true`. |
| `GET` | `/v1/models/{model_id}` | Details for a single model. |
| `GET` | `/healthz` | Health and loaded-engine info (no auth required). |
| `POST` | `/v1/chat/completions` | Chat completions; set `"stream": true` for Server-Sent Events. |

The `/v1/models` objects are OpenAI-shaped (`id`, `object`, `created`, `owned_by`) with extra fields `installed`, `ready`, `size` and `source` so clients can tell downloaded/sharded models from merely available ones.

Example chat request:

```bash
curl http://127.0.0.1:8000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model":"Qwen/Qwen3-0.6B","messages":[{"role":"user","content":"Ciao!"}],"max_tokens":64}'
```

Streaming uses OpenAI-style SSE chunks (`data: {...}`) terminated by `data: [DONE]`. Set `"stream_options":{"include_usage":true}` to receive token usage as a final chunk. Requests are serialized because AirLLM streams layers from disk: one generation at a time. If `AIRLLM_API_KEY` is set, clients must send `X-API-Key` or `Authorization: Bearer <key>` (health checks stay public).

All settings can be persisted in `.env` (see `config.example.env`): `AIRLLM_HOST`, `AIRLLM_PORT`, `AIRLLM_MODEL`, `AIRLLM_API_KEY`, `AIRLLM_HF_TOKEN`, `AIRLLM_MAX_SEQ_LEN`, `AIRLLM_COMPRESSION`.

## Managing models

```bash
airllm models list                 # locally available models and shard status
airllm models list --available     # also show the curated catalog + Hub search
airllm models search Qwen3         # search text-generation models on Hugging Face
airllm models install Qwen/Qwen3-0.6B   # download weights and build AirLLM shards
airllm models remove Qwen/Qwen3-0.6B    # delete from the HF cache
airllm models paths                # show cache and custom-path locations
```

Installed models are discovered with `huggingface_hub.scan_cache_dir()` (including whether the `splitted_model` shards exist). Local checkpoints can be registered by writing `{"paths": ["/path/to/model"]}` into `models.json` (gitignored). Gated models need `HF_TOKEN` / `AIRLLM_HF_TOKEN` accepted on Hugging Face. The model catalog in `airllm_models.py` is only a shortcut: Hub search can discover any supported text-generation model.

## Main options

These work on every platform; the native wrappers forward them to the core:

| Option | Meaning |
|---|---|
| `--version 4.0.1` | Pin a version instead of `latest` |
| `--venv /path/to/venv` | Use a custom venv location |
| `--torch cu128` | Install torch from a specific index: `cpu`, `cu118`, `cu124`, `cu126`, `cu128`, `cu130` |
| `--extras bitsandbytes,flash-attn` | Optional dependencies |
| `--force` | Force a reinstall even if the version is already correct |
| `airllm-installer check` | Exit with code `10` when an update is available (useful in scripts/CI) |
| `airllm-installer verify` | Only run the import + `pip check` verification |
| `airllm-installer --yes uninstall` | Remove the venv and `state.json` |

On Windows use the equivalent PowerShell switches: `-Version`, `-Venv`, `-Torch`, `-Extras`, `-Force`, `-Check`, `-Status`, `-Verify`.

### Persistent configuration

Copy `config.example.env` to `.env` and edit it; the core reads it on every run. Environment variables take precedence.

```bash
cp config.example.env .env
```

## Automatic updates

```bash
./install.sh --schedule      # Linux: systemd user timer, once a day
./install.sh --schedule      # macOS: LaunchAgent, every 24 hours
```

On Windows, from PowerShell (with the appropriate permissions):

```powershell
.\install.ps1 -Schedule      # Scheduled task "AirLLM Auto Update", daily at 04:00
.\install.ps1 -Unschedule
```

Both jobs call `update`, which queries PyPI and reinstalls only when necessary. If the check fails because the network is unavailable, the existing installation is still verified and repaired.

## GPU notes

- `AIRLLM_TORCH=auto` (default) uses the standard PyPI torch wheel: on Linux/Windows it includes CUDA support, on Apple Silicon it uses MPS. A recent NVIDIA driver is required (tested with driver 580 / CUDA 13).
- On Linux the installer, the server and the `airllm` shell automatically add the venv's `nvidia-*/lib` folders to `LD_LIBRARY_PATH`. Without this, some torch wheels report `cuda_available=True` but abort on the first CUDA operation with `Cannot load symbol cudnnGetVersion`.
- With older drivers, select an explicit index, e.g. `--torch cu118` or `--torch cu128`.
- `flash-attn` only has prebuilt wheels for certain CUDA combinations. If compilation fails, simply omit the extra: AirLLM still works without it.
- On macOS, `bitsandbytes` and `flash-attn` are skipped automatically because they require CUDA; `mlx` and `mlx-lm` are installed only there.

Note: the first inference with a large model downloads the weights and splits them into layer shards on disk (`~/.cache/huggingface`), so keep plenty of free space. AirLLM 4.x requires `transformers<6`; the constraint is already enforced by the installer.

## Repository layout

```
airllm-installer/
├── airllm_installer.py   # cross-platform core (install/update/check/status/verify/...)
├── install.sh            # Linux + macOS
├── update.sh             # Linux + macOS
├── status.sh             # wrapper for status/check/verify/uninstall/schedule
├── run.sh                # run code inside the venv
├── install.ps1           # Windows
├── update.ps1            # Windows
├── install.bat           # double-click wrapper for Windows
├── symlink.sh            # create both global commands (Linux + macOS)
├── symlink.ps1           # create both global commands (Windows)
├── airllm_shell.sh       # `airllm` dedicated shell (Linux + macOS)
├── airllm_shell.ps1      # `airllm` dedicated shell (Windows)
├── airllm_tui.py         # Textual management TUI
├── airllm_models.py      # model catalog, cache scan, Hub search, install/remove
├── airllm_engine.py      # lazy AirLLM engine + streaming generation
├── airllm_server.py      # OpenAI-compatible FastAPI server
├── tests/                # API and model-manager tests
├── run.ps1               # run code inside the venv (Windows)
├── config.example.env    # configuration template
├── smoke_test.py         # quick health check
├── state.json            # generated (gitignored)
├── installer.log         # generated (gitignored)
├── server.log            # generated (gitignored)
├── models.json           # generated/optional local model paths (gitignored)
└── venv/                 # generated (gitignored)
```

`.gitignore` already excludes `venv/`, `.env`, `state.json`, `models.json`, `server.log` and the installer log.

## License

MIT (see `LICENSE`). AirLLM itself is Apache 2.0 and remains Gavin Li's project.
