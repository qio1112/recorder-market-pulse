import asyncio

import httpx
import pytest

from main.llm.providers import (
    ProviderConfig,
    ProviderRunner,
    _docker_host_safe_base_url,
    is_provider_unavailable,
)


def _provider(name):
    return ProviderConfig(
        name=name,
        model="model",
        base_url="http://example.test/v1",
        api_key="key",
        timeout_seconds=1,
        temperature=0.2,
    )


def test_provider_runner_uses_next_provider_only_when_unavailable(monkeypatch):
    calls = []

    async def fake_create_model(config, *, max_tokens):
        return object(), config.model

    async def operation(provider, model, model_name):
        calls.append(provider.name)
        if provider.name == "primary":
            raise httpx.ConnectError("offline")
        return "ok"

    monkeypatch.setattr("main.llm.providers.create_chat_model", fake_create_model)

    result = asyncio.run(ProviderRunner([_provider("primary"), _provider("secondary")]).run(
        operation,
        max_tokens=10,
    ))

    assert calls == ["primary", "secondary"]
    assert result.value == "ok"
    assert result.provider == "secondary"


def test_provider_runner_does_not_fail_over_for_application_errors(monkeypatch):
    calls = []

    async def fake_create_model(config, *, max_tokens):
        return object(), config.model

    async def operation(provider, model, model_name):
        calls.append(provider.name)
        raise ValueError("invalid structured output")

    monkeypatch.setattr("main.llm.providers.create_chat_model", fake_create_model)

    with pytest.raises(ValueError, match="invalid structured output"):
        asyncio.run(ProviderRunner([_provider("primary"), _provider("secondary")]).run(
            operation,
            max_tokens=10,
        ))

    assert calls == ["primary"]


def test_lm_studio_localhost_is_mapped_inside_docker(monkeypatch):
    monkeypatch.setattr("main.llm.providers.os.path.exists", lambda path: path == "/.dockerenv")
    monkeypatch.delenv("LLM_ALLOW_DOCKER_LOCALHOST", raising=False)

    mapped = _docker_host_safe_base_url("http://localhost:1234/v1")

    assert mapped == "http://host.docker.internal:1234/v1"


def test_http_5xx_is_classified_as_provider_unavailable():
    request = httpx.Request("GET", "http://lm-studio.test/v1/models")
    response = httpx.Response(503, request=request)
    error = httpx.HTTPStatusError("unavailable", request=request, response=response)

    assert is_provider_unavailable(error) is True
