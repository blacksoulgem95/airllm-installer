#!/usr/bin/env python3
"""OpenAI-compatible HTTP server backed by AirLLM.

Endpoints:
  GET  /v1/models            (alias: /models)
  GET  /v1/models/{model_id}
  GET  /healthz
  POST /v1/chat/completions   (stream=true -> Server-Sent Events)
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import queue
import sys
import threading
import time
import uuid
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import airllm_engine  # noqa: E402
import airllm_installer  # noqa: E402
import airllm_models  # noqa: E402

app = FastAPI(title="AirLLM OpenAI-compatible API", version="1.0.0")
engine = airllm_engine.ModelEngine()


class ChatMessage(BaseModel):
    role: str
    content: str


class ChatCompletionRequest(BaseModel):
    model: str | None = None
    messages: list[ChatMessage]
    max_tokens: int = Field(default=256, ge=1, le=8192)
    temperature: float = Field(default=0.7, ge=0, le=2)
    stop: str | list[str] | None = None
    stream: bool = False
    stream_options: dict | None = None


def default_model() -> str | None:
    return os.environ.get("AIRLLM_MODEL") or None


def auth(request: Request) -> None:
    expected = os.environ.get("AIRLLM_API_KEY")
    if not expected:
        return
    provided = request.headers.get("x-api-key")
    if not provided:
        authorization = request.headers.get("authorization", "")
        provided = authorization[7:] if authorization.lower().startswith("bearer ") else None
    if provided != expected:
        raise HTTPException(status_code=401, detail="Invalid API key")


def error_response(status: int, message: str, error_type: str = "invalid_request_error") -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"error": {"message": message, "type": error_type, "param": None, "code": None}},
    )


def model_object(model: dict, created: int) -> dict:
    return {
        "id": model["id"],
        "object": "model",
        "created": created,
        "owned_by": model.get("family") or "airllm",
        "installed": bool(model.get("installed")),
        "ready": bool(model.get("ready")),
        "size": model.get("size", ""),
        "source": model.get("source", ""),
    }


@app.exception_handler(airllm_engine.GenerationError)
async def generation_error_handler(_request: Request, exc: airllm_engine.GenerationError) -> JSONResponse:
    return error_response(500, str(exc), "server_error")


@app.get("/healthz")
async def healthz() -> dict:
    return {"status": "ok", "engine": engine.info()}


@app.get("/v1/models", dependencies=[Depends(auth)])
async def list_models(search: str = "", installed_only: bool = False) -> dict:
    models = await asyncio.to_thread(airllm_models.available_models, search, 20)
    if installed_only:
        models = [model for model in models if model.get("installed")]
    created = int(time.time())
    return {"object": "list", "data": [model_object(model, created) for model in models]}


@app.get("/models", dependencies=[Depends(auth)])
async def list_models_alias(search: str = "", installed_only: bool = False) -> dict:
    return await list_models(search=search, installed_only=installed_only)


@app.get("/v1/models/{model_id:path}", dependencies=[Depends(auth)])
async def retrieve_model(model_id: str) -> dict:
    models = await asyncio.to_thread(airllm_models.available_models, "", 50)
    for model in models:
        if model["id"] == model_id:
            return model_object(model, int(time.time()))
    return error_response(404, f"Unknown model: {model_id}")


def completion_object(model_id: str, text: str, usage: dict) -> dict:
    return {
        "id": "chatcmpl-" + uuid.uuid4().hex[:12],
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model_id,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": text},
                "finish_reason": "stop",
            }
        ],
        "usage": usage,
    }


def chunk_object(model_id: str, delta: dict, finish_reason: str | None = None,
                 completion_id: str | None = None) -> dict:
    return {
        "id": completion_id or "chatcmpl-" + uuid.uuid4().hex[:12],
        "object": "chat.completion.chunk",
        "created": int(time.time()),
        "model": model_id,
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}],
    }


@app.post("/v1/chat/completions", dependencies=[Depends(auth)])
async def chat_completions(payload: ChatCompletionRequest) -> object:
    model_id = payload.model or default_model()
    if not model_id:
        return error_response(400, "A model is required (send 'model' or set AIRLLM_MODEL)")

    messages = [item.model_dump() for item in payload.messages]
    options = {
        "hf_token": os.environ.get("HF_TOKEN") or os.environ.get("AIRLLM_HF_TOKEN"),
        "max_seq_len": int(os.environ.get("AIRLLM_MAX_SEQ_LEN", "512")),
        "compression": os.environ.get("AIRLLM_COMPRESSION") or None,
    }
    try:
        await asyncio.to_thread(engine.load, model_id, **options)
    except airllm_engine.GenerationError as exc:
        return error_response(500, str(exc), "server_error")

    common = {
        "messages": messages,
        "max_tokens": payload.max_tokens,
        "temperature": payload.temperature,
        "stop": payload.stop,
    }

    if not payload.stream:
        try:
            result = await asyncio.to_thread(engine.generate, **common)
        except Exception as exc:
            return error_response(500, str(exc), "server_error")
        return completion_object(model_id, result["text"], result["usage"])

    chunks: queue.Queue = queue.Queue()
    completion_id = "chatcmpl-" + uuid.uuid4().hex[:12]

    def produce() -> None:
        def on_token(text: str) -> None:
            if text:
                chunks.put(text)

        try:
            result = engine.generate(on_token=on_token, stream=True, **common)
            usage = result["usage"]
            if bool((payload.stream_options or {}).get("include_usage")):
                chunks.put(("__usage__", usage))
        except Exception as exc:
            chunks.put(("__error__", str(exc)))
        finally:
            chunks.put(None)

    threading.Thread(target=produce, daemon=True).start()

    async def events():
        yield "data: " + json.dumps(chunk_object(model_id, {"role": "assistant", "content": ""}, completion_id=completion_id), ensure_ascii=False) + "\n\n"
        while True:
            item = await asyncio.to_thread(chunks.get)
            if item is None:
                break
            if isinstance(item, tuple):
                if item[0] == "__error__":
                    yield "data: " + json.dumps({"error": {"message": item[1], "type": "server_error"}}, ensure_ascii=False) + "\n\n"
                elif item[0] == "__usage__":
                    yield "data: " + json.dumps({"usage": item[1]}, ensure_ascii=False) + "\n\n"
                continue
            yield "data: " + json.dumps(chunk_object(model_id, {"content": item}, completion_id=completion_id), ensure_ascii=False) + "\n\n"
        yield "data: " + json.dumps(chunk_object(model_id, {}, "stop", completion_id), ensure_ascii=False) + "\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="airllm serve", description="OpenAI-compatible AirLLM server")
    parser.add_argument("--host", default=os.environ.get("AIRLLM_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("AIRLLM_PORT", "8000")))
    parser.add_argument("--model", default=default_model(), help="Default model id (or set AIRLLM_MODEL)")
    parser.add_argument("--api-key", default=os.environ.get("AIRLLM_API_KEY"))
    parser.add_argument("--max-seq-len", type=int, default=int(os.environ.get("AIRLLM_MAX_SEQ_LEN", "512")))
    args = parser.parse_args(argv)

    if args.model:
        os.environ["AIRLLM_MODEL"] = args.model
    if args.api_key:
        os.environ["AIRLLM_API_KEY"] = args.api_key
    os.environ["AIRLLM_MAX_SEQ_LEN"] = str(args.max_seq_len)
    airllm_installer.prepare_library_paths()

    import uvicorn

    print(f"AirLLM API: http://{args.host}:{args.port}/v1  (model: {args.model or 'per-request'})", flush=True)
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    sys.exit(main())
