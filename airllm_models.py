#!/usr/bin/env python3
"""Model discovery and management for AirLLM.

- ``installed``: models already present in the Hugging Face cache (with or without
  AirLLM layer shards) and user-defined local paths.
- ``available``: a curated catalog of AirLLM-compatible models plus a live
  Hugging Face Hub search (results are cached in memory for a few minutes).
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
CUSTOM_MODELS_FILE = HERE / "models.json"
HF_API_URL = "https://huggingface.co/api/models"
SEARCH_CACHE_SECONDS = 600
_search_cache: dict[tuple[str, int], tuple[float, list[dict]]] = {}

# Curated, known-good checkpoints. `gated` models require an HF token accepted
# on the Hugging Face website. This is only a convenience catalog: the Hub search
# can discover any other text-generation model supported by AirLLM.
CATALOG: list[dict] = [
    {"id": "Qwen/Qwen3-0.6B", "family": "Qwen3", "params": "0.6B", "gated": False},
    {"id": "Qwen/Qwen3-1.7B", "family": "Qwen3", "params": "1.7B", "gated": False},
    {"id": "Qwen/Qwen3-4B", "family": "Qwen3", "params": "4B", "gated": False},
    {"id": "Qwen/Qwen3-8B", "family": "Qwen3", "params": "8B", "gated": False},
    {"id": "Qwen/Qwen3-14B", "family": "Qwen3", "params": "14B", "gated": False},
    {"id": "Qwen/Qwen3-32B", "family": "Qwen3", "params": "32B", "gated": False},
    {"id": "Qwen/Qwen3-235B-A22B", "family": "Qwen3", "params": "235B MoE", "gated": False},
    {"id": "Qwen/Qwen2.5-7B-Instruct", "family": "Qwen2.5", "params": "7B", "gated": False},
    {"id": "Qwen/Qwen2.5-72B-Instruct", "family": "Qwen2.5", "params": "72B", "gated": False},
    {"id": "unsloth/Meta-Llama-3.1-8B-Instruct", "family": "Llama 3.1", "params": "8B", "gated": False},
    {"id": "meta-llama/Llama-3.3-70B-Instruct", "family": "Llama 3.3", "params": "70B", "gated": True},
    {"id": "mistralai/Mistral-7B-Instruct-v0.3", "family": "Mistral", "params": "7B", "gated": False},
    {"id": "mistralai/Mixtral-8x7B-Instruct-v0.1", "family": "Mixtral", "params": "8x7B MoE", "gated": False},
    {"id": "deepseek-ai/DeepSeek-R1-Distill-Qwen-7B", "family": "DeepSeek R1", "params": "7B", "gated": False},
    {"id": "deepseek-ai/DeepSeek-R1-Distill-Qwen-32B", "family": "DeepSeek R1", "params": "32B", "gated": False},
    {"id": "deepseek-ai/DeepSeek-V3", "family": "DeepSeek V3", "params": "671B MoE", "gated": False},
    {"id": "microsoft/Phi-3-medium-4k-instruct", "family": "Phi", "params": "14B", "gated": False},
    {"id": "google/gemma-2-9b-it", "family": "Gemma", "params": "9B", "gated": True},
    {"id": "THUDM/glm-4-9b-chat", "family": "ChatGLM", "params": "9B", "gated": False},
    {"id": "01-ai/Yi-1.5-9B-Chat", "family": "Yi", "params": "9B", "gated": False},
    {"id": "internlm/internlm2_5-7b-chat", "family": "InternLM", "params": "7B", "gated": False},
]


def log(message: str = "") -> None:
    print(message, flush=True)


def hf_token() -> str | None:
    return os.environ.get("HF_TOKEN") or os.environ.get("AIRLLM_HF_TOKEN") or None


def hf_cache_dir() -> Path:
    custom = os.environ.get("HF_HUB_CACHE")
    if custom:
        return Path(custom).expanduser()
    home = os.environ.get("HF_HOME")
    return Path(home).expanduser() / "hub" if home else Path.home() / ".cache" / "huggingface" / "hub"


def dir_size(path: Path) -> int:
    total = 0
    if not path.exists():
        return 0
    if path.is_file():
        return path.stat().st_size
    try:
        for root, _dirs, files in os.walk(path):
            for name in files:
                try:
                    total += (Path(root) / name).stat().st_size
                except OSError:
                    pass
    except OSError:
        pass
    return total


def human_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{value:.1f} TB"


def custom_paths() -> list[Path]:
    try:
        data = json.loads(CUSTOM_MODELS_FILE.read_text(encoding="utf-8"))
        paths = data.get("paths", []) if isinstance(data, dict) else data
        return [Path(p).expanduser() for p in paths if isinstance(p, str)]
    except (OSError, ValueError, TypeError):
        return []


def _repo_snapshots(repo_path: Path) -> list[Path]:
    snapshots = repo_path / "snapshots"
    if not snapshots.is_dir():
        return []
    try:
        return sorted((p for p in snapshots.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return []


def installed_models() -> list[dict]:
    """Return every model already available locally, with shard/readiness info."""
    results: list[dict] = []
    cache = hf_cache_dir()
    try:
        from huggingface_hub import scan_cache_dir

        info = scan_cache_dir(str(cache))
        for repo in info.repos:
            if repo.repo_type != "model":
                continue
            snapshots = _repo_snapshots(repo.repo_path)
            snapshot = snapshots[0] if snapshots else None
            shards = [p for p in snapshots if (p / "splitted_model").is_dir()]
            results.append(
                {
                    "id": repo.repo_id,
                    "installed": True,
                    "ready": bool(shards),
                    "size_bytes": repo.size_on_disk,
                    "size": human_size(repo.size_on_disk),
                    "path": str((shards[0] / "splitted_model") if shards else (snapshot or repo.repo_path)),
                    "source": "hf_cache",
                    "family": repo.repo_id.split("/")[0] if "/" in repo.repo_id else "local",
                }
            )
    except Exception as exc:  # CacheNotFound, permission issues, old hub versions
        # Minimal fallback: parse the standard `models--org--name` layout.
        if cache.is_dir():
            for entry in cache.iterdir():
                if not entry.is_dir() or not entry.name.startswith("models--"):
                    continue
                repo_id = entry.name[len("models--") :].replace("--", "/", 1)
                snapshots = _repo_snapshots(entry)
                shards = [p for p in snapshots if (p / "splitted_model").is_dir()]
                size = dir_size(entry)
                results.append(
                    {
                        "id": repo_id,
                        "installed": True,
                        "ready": bool(shards),
                        "size_bytes": size,
                        "size": human_size(size),
                        "path": str(shards[0] / "splitted_model") if shards else str(entry),
                        "source": "hf_cache",
                        "family": repo_id.split("/")[0],
                    }
                )
        else:
            log(f"Cache Hugging Face non disponibile: {exc}")

    for path in custom_paths():
        if not path.is_dir():
            continue
        size = dir_size(path)
        results.append(
            {
                "id": str(path),
                "installed": True,
                "ready": (path / "splitted_model").is_dir(),
                "size_bytes": size,
                "size": human_size(size),
                "path": str(path),
                "source": "local",
                "family": "local",
            }
        )
    return sorted(results, key=lambda item: item["id"].lower())


def installed_ids() -> set[str]:
    return {item["id"] for item in installed_models()}


def search_hub(query: str = "", limit: int = 20) -> list[dict]:
    """Search text-generation models on the Hub. Network errors are non-fatal."""
    key = (query.strip().lower(), limit)
    cached = _search_cache.get(key)
    if cached and time.time() - cached[0] < SEARCH_CACHE_SECONDS:
        return cached[1]

    params = {"limit": str(limit), "sort": "downloads", "direction": "-1", "pipeline_tag": "text-generation"}
    if query.strip():
        params["search"] = query.strip()
    url = HF_API_URL + "?" + urllib.parse.urlencode(params)
    headers = {"User-Agent": "airllm-installer/1.0"}
    token = hf_token()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=15) as response:
            payload = json.load(response)
        results = [
            {
                "id": item["id"],
                "family": item["id"].split("/")[0] if "/" in item["id"] else "local",
                "downloads": item.get("downloads", 0),
                "gated": bool(item.get("gated", False)),
            }
            for item in payload
            if isinstance(item, dict)
            and item.get("id")
            # AirLLM loads safetensors checkpoints; quantized/GGUF repos are not usable.
            and not any(
                tag in item["id"].lower()
                for tag in ("gguf", "onnx", "awq", "gptq", "exl2", "-mlx", ".mlx")
            )
        ]
    except Exception as exc:
        log(f"Ricerca Hugging Face non riuscita: {exc}")
        results = []
    _search_cache[key] = (time.time(), results)
    return results


def available_models(query: str = "", limit: int = 20) -> list[dict]:
    """Curated catalog + live Hub results, deduplicated and marked as installed."""
    installed = installed_models()
    by_id = {item["id"]: dict(item) for item in installed}
    needle = query.strip().lower()

    for item in CATALOG:
        if needle and needle not in item["id"].lower() and needle not in item.get("family", "").lower():
            continue
        entry = dict(item)
        entry.setdefault("gated", False)
        entry.setdefault("params", "")
        by_id.setdefault(entry["id"], {**entry, "installed": False, "ready": False, "size": "", "size_bytes": 0, "source": "catalog"})

    for item in search_hub(query, limit):
        entry = dict(item)
        entry.setdefault("gated", False)
        entry.setdefault("params", "")
        by_id.setdefault(entry["id"], {**entry, "installed": False, "ready": False, "size": "", "size_bytes": 0, "source": "hub"})

    return sorted(by_id.values(), key=lambda item: (not item.get("installed", False), item["id"].lower()))


def model_info(model_id: str) -> dict | None:
    for item in installed_models():
        if item["id"] == model_id:
            return item
    for item in CATALOG:
        if item["id"] == model_id:
            return {**item, "installed": False, "ready": False, "size": "", "size_bytes": 0, "source": "catalog"}
    return None


def install_model(model_id: str, *, compression: str | None = None, delete_original: bool = False,
                  on_log=lambda message: log(message)) -> dict:
    """Download weights and build the AirLLM layer shards (model ready offline)."""
    from huggingface_hub import snapshot_download

    import airllm_installer

    airllm_installer.prepare_library_paths()
    token = hf_token()
    on_log(f"Download weights: {model_id}")
    snapshot_download(model_id, token=token)
    on_log("Preparazione shard AirLLM (può richiedere molto tempo e spazio su disco)...")
    from airllm import AutoModel

    kwargs = {"hf_token": token, "delete_original": delete_original}
    if compression:
        kwargs["compression"] = compression
    AutoModel.from_pretrained(model_id, **kwargs)
    info = model_info(model_id) or {"id": model_id, "installed": True, "ready": True}
    on_log(f"Modello pronto: {model_id}")
    return info


def remove_model(model_id: str, *, on_log=lambda message: log(message)) -> bool:
    """Remove a cached Hugging Face model and its AirLLM shards."""
    removed = False
    try:
        from huggingface_hub import scan_cache_dir

        info = scan_cache_dir(str(hf_cache_dir()))
        for repo in info.repos:
            if repo.repo_type == "model" and repo.repo_id == model_id:
                revisions = [revision.commit_hash for revision in repo.revisions]
                if revisions:
                    strategy = info.delete_revisions(*revisions)
                    on_log(f"Rimossi {len(strategy.removed_files)} file, {human_size(strategy.freed_space)} liberati")
                    removed = True
                shutil.rmtree(repo.repo_path, ignore_errors=True)
                removed = True
    except Exception as exc:
        on_log(f"Avviso durante la rimozione dalla cache HF: {exc}")

    for path in custom_paths():
        if str(path) == model_id and path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
            removed = True
    return removed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="airllm models", description="Discover and manage AirLLM models")
    sub = parser.add_subparsers(dest="action")
    listing = sub.add_parser("list", help="List installed models (default)")
    listing.add_argument("--search", default="", help="Filter by name")
    listing.add_argument("--available", action="store_true", help="Include catalog and Hub results")
    search = sub.add_parser("search", help="Search the Hub")
    search.add_argument("query", nargs="?", default="")
    install = sub.add_parser("install", help="Download weights and create AirLLM shards")
    install.add_argument("model_id")
    install.add_argument("--compression", choices=["4bit", "8bit"])
    install.add_argument("--delete-original", action="store_true")
    remove = sub.add_parser("remove", help="Remove a cached model")
    remove.add_argument("model_id")
    sub.add_parser("paths", help="Show cache paths")
    args = parser.parse_args(argv)

    action = args.action or "list"
    if action == "list":
        models = available_models(args.search) if args.available else installed_models()
        if args.search:
            models = [m for m in models if args.search.lower() in m["id"].lower()]
        if not models:
            log("Nessun modello trovato.")
            return 0
        log(f"{'ID':48} {'STATO':16} {'DIMENSIONE':>10}  FAMIGLIA")
        for item in models:
            state = ("pronto" if item.get("ready") else "installato") if item.get("installed") else "disponibile"
            log(f"{item['id'][:48]:48} {state:16} {item.get('size', '') or '-':>10}  {item.get('family', '')}")
        return 0
    if action == "search":
        for item in available_models(args.query):
            log(f"{item['id']:55} {'installato' if item.get('installed') else 'disponibile':12} {item.get('family', '')}")
        return 0
    if action == "install":
        install_model(args.model_id, compression=args.compression, delete_original=args.delete_original)
        return 0
    if action == "remove":
        log("Rimosso: " + args.model_id if remove_model(args.model_id) else "Modello non trovato nella cache")
        return 0
    if action == "paths":
        log(f"HF cache     : {hf_cache_dir()}")
        log(f"Custom models: {CUSTOM_MODELS_FILE}")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
