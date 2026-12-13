import asyncio
import json

import httpx
import pytest
from openai import AsyncOpenAI

from main.llm.providers import load_provider_configs
from main.llm.runtime.client import OpenAIClient, response_input
from main.llm.runtime.contracts import Context, Settings, Turn
from main.llm.runtime.routing import UnknownModel, choose
from main.llm.runtime.usage import UsageStore
from main.llm.schemas import ModelRoute


def test_catalog_and_selection(monkeypatch):
    monkeypatch.setenv("OPENAI_LLM_MODEL", "old")
    providers = load_provider_configs()
    assert [p.key for p in providers] == ["local", "gpt-6-luna", "gpt-6.2-sol", "localBackup"]
    assert choose(providers, None) == [providers[0], providers[1], providers[3]]
    assert choose(providers, ModelRoute(primary="gpt-6.2-sol", fallback="none")) == [providers[2]]
    assert choose(providers, ModelRoute(fallback="gpt-6.2-sol")) == [providers[0], providers[2]]
    with pytest.raises(UnknownModel):
        choose(providers, ModelRoute(primary="old"))


def sse(*events):
    return httpx.Response(
        200,
        headers={"content-type": "text/event-stream"},
        text="".join("data: " + json.dumps(e) + "\n\n" for e in events) + "data: [DONE]\n\n",
    )


def run(runtime, handler, events, cloud=False):
    config = runtime.providers[0]
    if cloud:
        config = config.model_copy(update={"name": "openai", "model": "gpt-6-luna"})
    runtime.client = OpenAIClient()
    runtime.client.clients[config] = AsyncOpenAI(
        api_key="test",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        max_retries=0,
    )

    async def emit(event):
        events.append(event)

    async def request():
        session = runtime.session(
            Settings(key="chat", mode="agent", deadline=2, max_tokens=200), Context(emit=emit), config
        )
        try:
            return await session.turn([{"role": "user", "content": "Hi"}])
        finally:
            await runtime.client.close()

    return asyncio.run(request())


def test_local_stream_usage_and_tool_fragments(runtime):
    def handler(request):
        assert json.loads(request.content)["stream"]

        def tool(name, args):
            return {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {"index": 0, "id": "a", "function": {"name": name, "arguments": args}}
                            ]
                        }
                    }
                ]
            }

        return sse(
            {"choices": [{"delta": {"content": "First"}}]},
            tool("search_records", '{"queries":'),
            tool("", '["test"]}'),
            {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
            {"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 8, "total_tokens": 18}},
        )

    events = []
    turn = run(runtime, handler, events)
    assert turn.inputs == 10 and turn.outputs == 8
    assert events == [{"type": "delta", "text": "First"}]
    assert json.loads(turn.calls[0]["function"]["arguments"]) == {"queries": ["test"]}


def test_local_unsupported_stream_retries_same_model(runtime):
    requests = []

    def handler(request):
        body = json.loads(request.content)
        requests.append(body)
        if body.get("stream"):
            return httpx.Response(422, json={"error": {"message": "unsupported stream"}})
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"role": "assistant", "content": "Hi!"}, "finish_reason": "stop"}
                ]
            },
        )

    events = []
    assert run(runtime, handler, events).content == "Hi!"
    assert events == [{"type": "buffered"}]
    assert [r["model"] for r in requests] == ["primary", "primary"]


def test_partial_reply_does_not_trigger_replay(runtime):
    def handler(request):
        return sse({"choices": [{"delta": {"content": "Unfinished"}}]})

    with pytest.raises(ValueError, match="Interrupted"):
        run(runtime, handler, [])


@pytest.mark.parametrize("status", ["completed", "incomplete"])
def test_cloud_stream_cost_includes_cached_and_failed_calls(runtime, tmp_path, status):
    runtime.usage = UsageStore(tmp_path / "calls.db")

    def handler(request):
        body = json.loads(request.content)
        assert request.url.path.endswith("/responses") and not body["store"]
        assert body["input"] == [{"role": "user", "content": "Hi"}]
        response = {
            "status": status,
            "output": [
                {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": "你好"}],
                }
            ],
            "usage": {
                "input_tokens": 100,
                "input_tokens_details": {"cached_tokens": 50},
                "output_tokens": 10,
                "total_tokens": 110,
            },
        }
        return sse(
            {"type": "response.output_text.delta", "delta": "你好"},
            {"type": "response." + status, "response": response},
        )

    events = []
    if status == "completed":
        assert run(runtime, handler, events, True).content == "你好"
    else:
        with pytest.raises(ValueError, match="Incomplete"):
            run(runtime, handler, events, True)
    assert events == [{"type": "delta", "text": "你好"}]
    row = runtime.usage.report("month")["rows"][0]
    assert row["cost"] == pytest.approx(10.5e-6)
    assert row["cached"] == 50 and row["errors"] == int(status != "completed")
    assert "你好" not in json.dumps(row, ensure_ascii=False)


def test_cloud_tool_continuation():
    reasoning = {"type": "reasoning", "encrypted_content": "opaque"}
    tool = {"name": "search_records", "arguments": "{}"}
    result = response_input(
        [
            {
                "role": "assistant",
                "reasoning": [reasoning],
                "tool_calls": [{"id": "a", "function": tool}],
            },
            {"role": "tool", "tool_call_id": "a", "content": "results"},
        ]
    )
    assert result == [
        reasoning,
        {"type": "function_call", "call_id": "a", **tool},
        {"type": "function_call_output", "call_id": "a", "output": "results"},
    ]


def test_unpriced_calls_and_totals(tmp_path):
    store = UsageStore(tmp_path / "calls.db")
    store.record("chat", "local", "openai", "gpt-6.2-sol", "cancelled", True, 2, None)
    store.record(
        "chat", "local", "openai", "gpt-6.2-sol", "ok", True, 3, Turn("ignored", inputs=10, outputs=3)
    )
    row = store.report("7")["rows"][0]
    assert row["cost"] == pytest.approx(0.00005)
    assert row["missing"] == row["unpriced"] == row["cancelled"] == 1
    assert row["fallbacks"] == row["calls"] == 2


def test_catalog_only_probes_local_and_hides_credentials(monkeypatch):
    from main.llm.runtime.routing import models

    monkeypatch.setenv("LLM_MODEL", "gemma")
    monkeypatch.setenv("LLM_FALLBACK_MODEL", "unavailable")
    monkeypatch.setenv("OPENAI_API_KEY", "test-secret")
    providers = load_provider_configs()

    async def discover(self, url, **kwargs):
        assert url in [p.base_url.rstrip("/") + "/models" for p in providers if p.resolve_local_model]
        return httpx.Response(200, json={"data": [{"id": "gemma"}]}, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx.AsyncClient, "get", discover)
    result = asyncio.run(models(providers))
    assert [r["available"] for r in result] == [True, True, True, False]
    assert all(set(r) == {"id", "name", "available", "local"} for r in result)
    assert "test-secret" not in json.dumps(result)


def test_structured_sol_request_and_job_fallback(runtime, tmp_path, monkeypatch):
    from main.llm.schemas import RecordLabelsOutput

    monkeypatch.setenv("OPENAI_API_KEY", "test-secret")
    monkeypatch.setenv("LLM_MODEL", "gemma")
    local, _, sol, _ = load_provider_configs()
    store = UsageStore(tmp_path / "usage.db")
    runtime.usage = store
    runtime.client = OpenAIClient()

    def handler(request):
        body = json.loads(request.content)
        if body["model"] == "gemma":
            return httpx.Response(404, json={"error": {"message": "offline"}})
        assert body["model"] == "gpt-6.2-sol"
        assert body["text"]["format"]["type"] == "json_schema"
        assert body["reasoning"]["effort"] == "low" and body["store"] is False
        return httpx.Response(
            200,
            json={
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": '{"labels":["TEST"]}'}],
                    }
                ],
            },
        )

    for provider in (local, sol):
        runtime.client.clients[provider] = AsyncOpenAI(
            api_key="test",
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
            max_retries=0,
        )

    async def generate():
        session = runtime.session(
            Settings(key="record_labels", mode="structured", deadline=5, max_tokens=700),
            Context(providers=[local, sol]),
        )
        try:
            return await session.generate("prompt", "secret test content", RecordLabelsOutput)
        finally:
            await runtime.client.close()

    assert asyncio.run(generate()).labels == ["TEST"]
    rows = store.report("30")["rows"]
    assert len(rows) == 2 and sum(r["fallbacks"] for r in rows) == 1
    assert all(r["requested"] == "gemma" for r in rows)
    assert sum(r["errors"] for r in rows) == 1


def test_news_budget_serializes_workers_and_upgrades_usage(tmp_path, monkeypatch):
    import sqlite3
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import closing
    from datetime import datetime, timezone

    from main.llm.runtime.usage import NewsBudgetExceeded

    monkeypatch.setenv("APP_TIMEZONE", "UTC")
    path = tmp_path / "calls.db"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE calls(day TEXT, service TEXT, requested TEXT, provider TEXT,
                   model TEXT, status TEXT, fallback INTEGER, duration REAL, inputs INTEGER,
                   outputs INTEGER, cached INTEGER, cost REAL)""")
        db.execute("INSERT INTO calls VALUES (?, 'chat','local','local','local','ok',0,1,5,2,0,0)",
                   (datetime.now(timezone.utc).date().isoformat(),))
    store = UsageStore(path)
    assert store.report("month")["rows"][0]["searches"] == 0
    model = "gpt-6-luna"

    def reserve(_):
        try:
            return UsageStore(path).reserve_news(.05, model, model, False, 3000, 2)
        except NewsBudgetExceeded:
            return None

    with ThreadPoolExecutor(max_workers=5) as pool:
        holds = list(filter(None, pool.map(reserve, range(5))))
    assert len(holds) == 1
    store.record("stock_news", model, "openai", model, "ok", False, 1,
                 Turn("", inputs=1000, outputs=100, searches=1), holds[0])
    second = reserve(None)
    assert second
    store.record("stock_news", model, "openai", model, "cancelled", False, 1, None, second)
    assert reserve(None) is None
    row = next(r for r in store.report("month")["rows"] if r["service"] == "stock_news")
    assert row["calls"] == 2 and row["reserved"] > .03 and row["searches"] == 1
