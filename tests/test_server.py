"""Tests for the OpenAI-compatible API and the model manager (no real weights)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import airllm_models  # noqa: E402
import airllm_server  # noqa: E402


class FakeEngine:
    def __init__(self) -> None:
        self.loaded: str | None = None
        self.stream_flags: list[bool] = []

    def info(self) -> dict:
        return {"loaded": bool(self.loaded), "model": self.loaded, "device": "fake"}

    def load(self, model_id: str, **_options) -> None:
        self.loaded = model_id

    def generate(self, messages, *, on_token=None, stream=False, **_kwargs) -> dict:
        self.stream_flags.append(bool(stream))
        if on_token:
            for piece in ("Ciao", " mondo"):
                on_token(piece)
        return {
            "text": "Ciao mondo",
            "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5},
        }


@pytest.fixture
def client(monkeypatch) -> TestClient:
    fake = FakeEngine()
    monkeypatch.setattr(airllm_server, "engine", fake)
    monkeypatch.setattr(
        airllm_models,
        "available_models",
        lambda query="", limit=20: [
            {"id": "Qwen/Qwen3-0.6B", "installed": True, "ready": True, "size": "1.2 GB",
             "family": "Qwen3", "source": "hf_cache"},
            {"id": "mistralai/Mistral-7B-Instruct-v0.3", "installed": False, "ready": False,
             "size": "", "family": "Mistral", "source": "catalog"},
        ],
    )
    monkeypatch.delenv("AIRLLM_API_KEY", raising=False)
    client = TestClient(airllm_server.app)
    client.fake_engine = fake
    return client


def test_models_endpoint(client: TestClient) -> None:
    response = client.get("/v1/models")
    assert response.status_code == 200
    body = response.json()
    assert body["object"] == "list"
    assert body["data"][0]["id"] == "Qwen/Qwen3-0.6B"
    assert body["data"][0]["installed"] is True
    assert body["data"][1]["installed"] is False
    assert client.get("/models").json() == body
    installed = client.get("/v1/models?installed_only=true").json()
    assert len(installed["data"]) == 1


def test_chat_completion_non_stream(client: TestClient) -> None:
    response = client.post(
        "/v1/chat/completions",
        json={"model": "Qwen/Qwen3-0.6B", "messages": [{"role": "user", "content": "ciao"}]},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["object"] == "chat.completion"
    assert body["choices"][0]["message"]["content"] == "Ciao mondo"
    assert body["choices"][0]["finish_reason"] == "stop"
    assert body["usage"]["total_tokens"] == 5
    assert client.fake_engine.stream_flags[-1] is False


def test_chat_completion_stream(client: TestClient) -> None:
    response = client.post(
        "/v1/chat/completions",
        json={"model": "Qwen/Qwen3-0.6B", "messages": [{"role": "user", "content": "ciao"}], "stream": True},
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    payloads = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ") and line != "data: [DONE]"]
    contents = [chunk["choices"][0]["delta"].get("content") for chunk in payloads]
    assert "Ciao" in contents and " mondo" in contents
    assert payloads[-1]["choices"][0]["finish_reason"] == "stop"
    assert "data: [DONE]" in response.text
    assert client.fake_engine.stream_flags[-1] is True
    assert len({chunk["id"] for chunk in payloads}) == 1  # one completion id per SSE stream


def test_healthz(client: TestClient) -> None:
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_api_key_required(monkeypatch) -> None:
    monkeypatch.setenv("AIRLLM_API_KEY", "secret")
    fake = FakeEngine()
    monkeypatch.setattr(airllm_server, "engine", fake)
    client = TestClient(airllm_server.app)
    assert client.get("/v1/models").status_code == 401
    headers = {"X-API-Key": "secret"}
    assert client.get("/v1/models", headers=headers).status_code == 200
    assert client.get("/healthz").status_code == 200


def test_installed_models_from_cache_fallback(monkeypatch, tmp_path: Path) -> None:
    cache = tmp_path / "hub"
    repo = cache / "models--Qwen--Qwen3-0.6B" / "snapshots" / "abc123" / "splitted_model"
    repo.mkdir(parents=True)
    (repo / "layer_0.safetensors").write_bytes(b"0" * 1024)
    monkeypatch.setenv("HF_HUB_CACHE", str(cache))
    monkeypatch.delenv("AIRLLM_HF_TOKEN", raising=False)

    found = airllm_models.installed_models()
    assert any(item["id"] == "Qwen/Qwen3-0.6B" and item["ready"] for item in found)
