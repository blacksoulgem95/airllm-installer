#!/usr/bin/env python3
"""Quick health check for an AirLLM installation.

Usage:
    ./run.sh smoke_test.py
    ./run.sh smoke_test.py --model Qwen/Qwen3-0.6B   # also loads a small model
"""

from __future__ import annotations

import argparse
import importlib.metadata as md
import platform

import torch
import transformers
from airllm import AutoModel


def main() -> None:
    parser = argparse.ArgumentParser(description="Verifica dell'installazione di AirLLM")
    parser.add_argument("--model", help="ID Hugging Face di un modello piccolo da caricare")
    args = parser.parse_args()

    print("=== AirLLM smoke test ===")
    print(f"OS              : {platform.platform()}")
    print(f"Python          : {platform.python_version()}")
    print(f"airllm          : {md.version('airllm')}")
    print(f"torch           : {md.version('torch')}")
    print(f"transformers    : {md.version('transformers')}")
    print(f"CUDA available  : {torch.cuda.is_available()}")
    if hasattr(torch.backends, "mps"):
        print(f"MPS available   : {torch.backends.mps.is_available()}")
    print(f"AutoModel       : {AutoModel.__name__} OK")

    if args.model:
        print(f"Caricamento di {args.model} ...")
        model = AutoModel.from_pretrained(args.model)
        print(f"Modello pronto su {model.device}")

    print("=== OK ===")


if __name__ == "__main__":
    main()
