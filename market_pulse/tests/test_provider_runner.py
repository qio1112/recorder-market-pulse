import asyncio

import httpx
import pytest

from main.llm.providers import (
    NoLlmProviderAvailable,
    _docker_host_safe_base_url,
    is_provider_unavailable,
)
from main.llm.runtime.contracts import Context, Settings, Turn


def test_step_failover_keeps_selected_provider_and_tool_context(runtime):
    runtime.client.script.extend(
        [Turn("first"), httpx.ConnectError("offline"), Turn("second"), Turn("last")]
    )
    session = runtime.session(
        Settings(key="example", mode="agent", deadline=10, max_tokens=50, turns=3), Context()
    )
    messages = [{"role": "tool", "content": "fixture", "tool_call_id": "1"}]

    async def run():
        await session.turn([])
        await session.turn(messages)
        await session.turn(messages)
        with pytest.raises(ValueError, match="turn limit"):
            await session.turn(messages)

    asyncio.run(run())
    assert [c["model"] for c in runtime.client.calls] == ["primary", "primary", "secondary", "secondary"]
    assert runtime.client.calls[2]["messages"] == messages


@pytest.mark.parametrize(
    "private,error,expected",
    [
        (True, httpx.ConnectError("offline"), NoLlmProviderAvailable),
        (False, ValueError("application"), ValueError),
    ],
)
def test_no_failover_for_private_transcript_or_application_errors(runtime, private, error, expected):
    runtime.client.script.append(error)
    session = runtime.session(
        Settings(key="example", mode="agent", deadline=1, max_tokens=50), Context()
    )
    session.private = private
    with pytest.raises(expected):
        asyncio.run(session.turn([]))
    assert len(runtime.client.calls) == 1


def test_lm_studio_localhost_is_mapped_inside_docker(monkeypatch):
    monkeypatch.setattr("main.llm.providers.os.path.exists", lambda path: True)
    monkeypatch.delenv("LLM_ALLOW_DOCKER_LOCALHOST", raising=False)
    assert (
        _docker_host_safe_base_url("http://localhost:1234/v1") == "http://host.docker.internal:1234/v1"
    )
    assert _docker_host_safe_base_url("http://lan:1234/v1") == "http://lan:1234/v1"


def test_http_5xx_is_classified_as_provider_unavailable():
    request = httpx.Request("GET", "http://lm-studio.test/v1/models")
    response = httpx.Response(503, request=request)
    assert is_provider_unavailable(
        httpx.HTTPStatusError("unavailable", request=request, response=response)
    )


@pytest.mark.parametrize("mode", ["json_schema", "prompt"])
def test_model_transport_and_client_shutdown(runtime, mode):
    import json

    from openai import AsyncOpenAI

    from main.llm.runtime.client import OpenAIClient
    from main.llm.schemas import RecordLabelsOutput

    def handler(request):
        payload = json.loads(request.content)
        if mode == "prompt":
            assert "response_format" not in payload
            assert "labels" in payload["messages"][0]["content"]
        else:
            schema = payload["response_format"]["json_schema"]
            assert schema["strict"] and schema["schema"]["required"] == ["labels"]
        return httpx.Response(
            200,
            json={
                "id": "sample",
                "object": "chat.completion",
                "model": "test",
                "created": 1,
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": '{"labels":["OK"]}'},
                    }
                ],
            },
        )

    async def run():
        client = OpenAIClient()
        config = runtime.providers[0].model_copy(update={"structured_mode": mode})
        http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        client.clients[config] = AsyncOpenAI(api_key="fixture", http_client=http)
        result = await client.complete(
            config, "test", [{"role": "system", "content": "Test"}], 100, [], RecordLabelsOutput
        )
        assert result.content == '{"labels":["OK"]}'
        await client.close()
        assert http.is_closed

    asyncio.run(run())


def test_session_budget_caps_additional_requests(runtime):
    runtime.client.script.append(Turn("OK", tokens=20))
    session = runtime.session(
        Settings(key="test", mode="agent", max_tokens=20, token_budget=20, deadline=1), Context()
    )

    async def run():
        await session.turn([])
        with pytest.raises(ValueError, match="token budget"):
            await session.turn([])

    asyncio.run(run())
    assert len(runtime.client.calls) == 1
