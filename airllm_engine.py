#!/usr/bin/env python3
"""Lazy AirLLM engine used by the OpenAI-compatible server.

Only one model is kept in memory: AirLLM streams layers from disk and is not
safe to call concurrently, so every generation is serialized with a lock.
"""

from __future__ import annotations

import os
import sys
import threading
from typing import Callable, Iterable

HERE = os.path.dirname(os.path.abspath(__file__))


class GenerationError(RuntimeError):
    """Raised when the model cannot be loaded or generate fails."""


def _fallback_prompt(messages: Iterable[dict]) -> str:
    lines = []
    for message in messages:
        role = str(message.get("role", "user")).capitalize()
        lines.append(f"{role}: {message.get('content', '')}")
    lines.append("Assistant:")
    return "\n".join(lines)


class ModelEngine:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._model = None
        self._tokenizer = None
        self._model_id: str | None = None
        self._options: dict = {}

    @property
    def model_id(self) -> str | None:
        return self._model_id

    def info(self) -> dict:
        device = None
        if self._model is not None:
            device = str(getattr(self._model, "device", "unknown"))
        return {
            "loaded": self._model is not None,
            "model": self._model_id,
            "device": device,
            "options": dict(self._options),
        }

    def load(self, model_id: str, **options) -> None:
        """Load (or replace) the current model. Caller should hold no other lock."""
        with self._lock:
            if self._model_id == model_id and self._model is not None:
                changed = {k: v for k, v in options.items() if self._options.get(k) != v}
                if not changed:
                    return
            sys.path.insert(0, HERE)
            import airllm_installer

            airllm_installer.prepare_library_paths()
            import airllm  # imported lazily: torch is expensive

            kwargs = {"hf_token": options.get("hf_token") or os.environ.get("HF_TOKEN") or os.environ.get("AIRLLM_HF_TOKEN")}
            for key in ("compression", "max_seq_len", "delete_original", "prefetching"):
                if key in options and options[key] is not None:
                    kwargs[key] = options[key]
            try:
                model = airllm.AutoModel.from_pretrained(model_id, **kwargs)
            except Exception as exc:
                raise GenerationError(f"Impossibile caricare il modello {model_id}: {exc}") from exc
            self._model = model
            self._tokenizer = model.tokenizer
            self._model_id = model_id
            self._options = dict(options)

    def unload(self) -> None:
        with self._lock:
            self._model = None
            self._tokenizer = None
            self._model_id = None
            self._options = {}

    def _prepare(self, messages: list[dict]) -> tuple[object, int]:
        tokenizer = self._tokenizer
        try:
            prompt = tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        except Exception:
            prompt = _fallback_prompt(messages)
        encoded = tokenizer(prompt, return_tensors="pt", return_attention_mask=False, truncation=True,
                            max_length=int(self._options.get("max_seq_len") or 512), padding=False)
        input_ids = encoded["input_ids"]
        return input_ids, int(input_ids.shape[-1])

    @staticmethod
    def _apply_stop(text: str, stop: str | list[str] | None) -> str:
        if not stop:
            return text
        stops = [stop] if isinstance(stop, str) else list(stop)
        positions = [text.find(s) for s in stops if s and s in text]
        return text[: min(positions)] if positions else text

    def generate(
        self,
        messages: list[dict],
        *,
        max_tokens: int = 256,
        temperature: float = 0.7,
        stop: str | list[str] | None = None,
        on_token: Callable[[str], None] | None = None,
        stream: bool = False,
        model_id: str | None = None,
    ) -> dict:
        """Generate a reply. If ``stream`` is true, tokens are pushed to ``on_token``."""
        if model_id:
            self.load(model_id)
        if self._model is None or self._tokenizer is None:
            raise GenerationError("Nessun modello caricato: specifica 'model' nella richiesta o avvia il server con --model")

        import torch
        from transformers import TextIteratorStreamer

        with self._lock:
            input_ids, prompt_tokens = self._prepare(messages)
            generate_kwargs = {
                "max_new_tokens": max(1, min(int(max_tokens), 8192)),
                "use_cache": True,
                "return_dict_in_generate": True,
                "do_sample": float(temperature) > 0,
            }
            if float(temperature) > 0:
                generate_kwargs["temperature"] = float(temperature)
                generate_kwargs["top_p"] = 1.0

            if not stream:
                with torch.inference_mode():
                    output = self._model.generate(input_ids.to(self._model.device), **generate_kwargs)
                sequences = output.sequences
                new_tokens = sequences[0][input_ids.shape[-1] :]
                text = self._tokenizer.decode(new_tokens, skip_special_tokens=True)
                completion_tokens = int(new_tokens.shape[-1])
                if on_token and text:
                    on_token(text)
                return {
                    "text": self._apply_stop(text, stop),
                    "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens,
                              "total_tokens": prompt_tokens + completion_tokens},
                }

            streamer = TextIteratorStreamer(self._tokenizer, skip_prompt=True, skip_special_tokens=True)
            errors: list[Exception] = []
            generated: list[str] = []

            def produce() -> None:
                try:
                    with torch.inference_mode():
                        self._model.generate(input_ids.to(self._model.device), streamer=streamer, **generate_kwargs)
                except Exception as exc:  # surfaced after the stream is consumed
                    errors.append(exc)

            thread = threading.Thread(target=produce, daemon=True)
            thread.start()
            for chunk in streamer:
                generated.append(chunk)
                if on_token:
                    on_token(chunk)
            thread.join()
            if errors:
                raise GenerationError(f"Generazione interrotta: {errors[0]}") from errors[0]
            text = "".join(generated)
            return {
                "text": self._apply_stop(text, stop),
                "usage": {"prompt_tokens": prompt_tokens,
                          "completion_tokens": len(self._tokenizer.encode(text, add_special_tokens=False)),
                          "total_tokens": prompt_tokens + len(self._tokenizer.encode(text, add_special_tokens=False))},
            }
