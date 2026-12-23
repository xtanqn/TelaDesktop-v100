from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from app.config import SettingsStore
from app.llm_cloud import CloudProvider, normalize_endpoint
from app.llm_common import LlmError
from app.secrets import SecretStore


class FakeResponse:
    def __init__(self, status: int, body: dict | str | None = None) -> None:
        self.status_code = status
        self._body = body
        self.text = body if isinstance(body, str) else json.dumps(body or {})

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def iter_bytes(self):
        if isinstance(self._body, (dict, list)):
            yield json.dumps(self._body).encode("utf-8")
        elif isinstance(self._body, str):
            yield self._body.encode("utf-8")
        else:
            yield b""


class FakeClient:
    def __init__(self, response: FakeResponse | Exception) -> None:
        self.response = response
        self.requests: list[dict] = []

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def stream(self, method, url, json=None, headers=None):
        self.requests.append({"method": method, "url": url, "json": json, "headers": headers})
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


def _provider(tmp_path: Path, response: FakeResponse | Exception):
    settings = SettingsStore(tmp_path / "settings.json")
    settings.update(
        {
            "promptAssistant": {
                "cloud": {
                    "baseUrl": "https://api.example.com/v1",
                    "model": "example-model",
                    "temperature": 0.4,
                    "maxTokens": 1234,
                }
            }
        }
    )
    secrets = SecretStore(tmp_path / "secrets.json")
    secrets.set_llm_api_key("sk-test")
    client = FakeClient(response)
    return CloudProvider(settings, secrets, client_factory=lambda: client), client


def test_endpoint_normalization() -> None:
    assert normalize_endpoint("https://api.example.com") == "https://api.example.com/v1/chat/completions"
    assert normalize_endpoint("https://api.example.com/v1") == "https://api.example.com/v1/chat/completions"
    assert (
        normalize_endpoint("https://api.example.com/v1/chat/completions")
        == "https://api.example.com/v1/chat/completions"
    )


def test_chat_shapes_request_and_parses_usage(tmp_path: Path) -> None:
    response = FakeResponse(
        200,
        {
            "model": "example-model-0613",
            "choices": [{"message": {"content": "hello"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 3},
        },
    )
    provider, client = _provider(tmp_path, response)
    result = provider.chat(
        [{"role": "user", "content": "hi"}],
        temperature=0.2,
        max_tokens=321,
    )
    assert result.content == "hello"
    assert result.model == "example-model-0613"
    assert result.usage == {"promptTokens": 10, "completionTokens": 3}
    request = client.requests[0]
    assert request["url"].endswith("/v1/chat/completions")
    assert request["headers"]["Authorization"] == "Bearer sk-test"
    assert request["json"]["temperature"] == 0.2
    assert request["json"]["max_tokens"] == 321


def test_auth_error_maps(tmp_path: Path) -> None:
    provider, _client = _provider(tmp_path, FakeResponse(401, "bad key"))
    with pytest.raises(LlmError) as excinfo:
        provider.chat([{"role": "user", "content": "hi"}])
    assert excinfo.value.code == "LLM_AUTH_FAILED"


def test_rate_limit_maps(tmp_path: Path) -> None:
    provider, _client = _provider(tmp_path, FakeResponse(429, "slow down"))
    with pytest.raises(LlmError) as excinfo:
        provider.chat([{"role": "user", "content": "hi"}])
    assert excinfo.value.code == "LLM_RATE_LIMITED"


def test_timeout_maps(tmp_path: Path) -> None:
    provider, _client = _provider(tmp_path, TimeoutError("timed out"))
    with pytest.raises(LlmError) as excinfo:
        provider.chat([{"role": "user", "content": "hi"}])
    assert excinfo.value.code == "LLM_TIMEOUT"


def test_empty_content_is_rejected(tmp_path: Path) -> None:
    provider, _client = _provider(
        tmp_path,
        FakeResponse(200, {"choices": [{"message": {"content": " "}}]}),
    )
    with pytest.raises(LlmError) as excinfo:
        provider.chat([{"role": "user", "content": "hi"}])
    assert excinfo.value.code == "LLM_BAD_RESPONSE"


def test_cancel_stops_reading(tmp_path: Path) -> None:
    provider, _client = _provider(
        tmp_path,
        FakeResponse(200, {"choices": [{"message": {"content": "hello"}}]}),
    )
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(LlmError) as excinfo:
        provider.chat([{"role": "user", "content": "hi"}], cancel=cancel)
    assert excinfo.value.code == "LLM_CANCELLED"


def test_env_key_wins_over_file(tmp_path: Path, monkeypatch) -> None:
    secrets = SecretStore(tmp_path / "secrets.json")
    secrets.set_llm_api_key("file-key")
    monkeypatch.setenv("TELA_LLM_API_KEY", "env-key")
    assert secrets.llm_api_key() == "env-key"
    assert secrets.key_set() is True
