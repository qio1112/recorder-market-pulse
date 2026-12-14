"""Exercise the actual ASGI routes, lifespan and aliases with synthetic dependencies."""

import asyncio
import base64
from datetime import datetime, timedelta, timezone

import httpx
import jwt
import numpy as np
import pytest
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient
from yfinance.exceptions import YFRateLimitError

from main.data_source.instrument_profile import Profile
from main.llm import qdrant_embeddings as qe
from main.llm.registry import build_registry
from main.llm.runtime.contracts import Turn
from main.llm.schemas import NewsArticle
from main.llm.tools.web_search import SearchDegraded, SearchUnavailable

KEY = b"test-fixture-signing-key-32-bytes"
CHAT = {"messages": [{"role": "user", "content": "Hi"}]}


def headers(scope="llm", expired=False, admin=True):
    now = datetime.now(timezone.utc)
    token = jwt.encode(
        {
            "iss": "recorder-backend",
            "aud": "market-pulse",
            "sub": "42",
            "admin": admin,
            "scope": scope,
            "iat": now - timedelta(minutes=2),
            "exp": now + timedelta(seconds=-10 if expired else 120),
        },
        KEY,
        algorithm="HS256",
    )
    return {"Authorization": f"Bearer {token}"}


class Embedding:
    def get_sentence_embedding_dimension(self):
        return 2

    def encode(self, *args, **kwargs):
        return np.array([1.0, 0.0])


class Market:
    async def resolve(self, symbol):
        return Profile(symbol, "EQUITY", "Apple Inc.")

    async def search(self, query, **kwargs):
        return [
            NewsArticle(
                title="Apple unveils new products",
                publish_time="just now",
                publisher="Example",
                link="https://example.test",
            )
        ]


@pytest.fixture
def client(runtime, monkeypatch):
    monkeypatch.setenv("MARKET_PULSE_WARM_EMBEDDINGS", "false")
    db = QdrantClient(":memory:")
    qe.ensure_collection(db, qe.COLLECTION, 2)
    monkeypatch.setenv("MARKET_PULSE_AUTH_SECRET", base64.b64encode(KEY).decode())
    monkeypatch.setattr(qe, "get_embed_model", Embedding)
    monkeypatch.setattr(qe, "get_qdrant_client", lambda: db)
    monkeypatch.setattr(
        "main.llm.services.stock_news.service.get_default_news_symbols_from_file", lambda: ["AAPL"]
    )
    import importlib

    api = importlib.import_module("main.api.app")
    monkeypatch.setattr(
        api,
        "build_registry",
        lambda records: build_registry(records, runtime=runtime, web=Market(), resolver=Market()),
    )
    try:
        with TestClient(api.app) as test_client:
            yield test_client
    finally:
        db.close()


def post_searxng(client, runtime):
    original = runtime.providers
    runtime.providers = [p.model_copy(update={"key": p.name}) for p in original]
    route = {"primary": "primary", "fallback": "secondary", "searchProvider": "searxng"}
    try:
        return client.post("/news/stock-summary", json={"routing": route}, headers=headers())
    finally:
        runtime.providers = original


def test_news_api_accepts_typed_rows_and_rejects_invalid_topics(client, runtime, monkeypatch):
    monkeypatch.setattr("main.llm.services.stock_news.service.get_default_news_symbols_from_file",
                        lambda: ["AAPL", "topic:黄金价格"])
    assert client.get("/news/symbols", headers=headers()).json() == ["AAPL", "topic:黄金价格"]
    for row in ("topic:gold\nAMD", "topic:gold!", "topic:", "gold price", "bad:gold", ""):
        assert client.post("/news/stock-summary", json={"symbols": [row]}, headers=headers()).status_code == 422
    assert not runtime.client.calls


def test_all_routes_and_aliases(client, runtime):
    runtime.client.script.extend(
        [
            Turn("OK"),
            Turn('{"labels":["Apple"]}'),
            Turn('{"title":"Greeting","labels":[]}'),
            Turn('{"stories":[{"article_id":1,"summary":"New Apple products."}]}'),
            Turn('{"reply":"OK"}'),
            Turn('{"reply":"OK"}'),
        ]
    )
    assert client.post("/llm/chat", json=CHAT, headers=headers()).json() == {
        "reply": "OK",
        "recordIds": [],
        "toolUsages": [],
        "provider": "primary",
        "model": "primary",
    }
    labels = client.post(
        "/llm/record-labels", json={"maxLabels": 1, "content": "Apple"}, headers=headers()
    )
    assert labels.json() == {"labels": ["APPLE"]}
    assert client.post("/llm/chat-record", json=CHAT, headers=headers()).json() == {
        "title": "Greeting", "summary": "**User**\n\nHi", "labels": [], "source": "llm_chat",
    }
    assert client.get("/news/symbols").status_code == 401
    assert client.get("/news/symbols", headers=headers()).json() == ["AAPL"]
    news = post_searxng(client, runtime).json()
    assert set(news) == {"generated_at", "summaries", "provider", "model"}
    summary = news["summaries"][0]
    assert summary["symbol"] == "AAPL" and summary["article_count"] == 1
    assert summary["instrument_resolved"] is True
    assert summary["articles"][0]["news_summary"] == "New Apple products."
    assert set(summary["articles"][0]) == {
        "news_summary",
        "search_sources",
        "title",
        "link",
        "summary",
        "publish_time",
        "publisher",
    }
    health = client.get("/llm/health", headers=headers()).json()
    assert health["selected_provider"] == "primary" and len(health["providers"]) == 2
    assert client.get("/health").json() == {"status": "ok"}


@pytest.mark.parametrize("failed_window", ["week", None])
def test_news_preserves_verified_articles_when_one_search_degrades(client, runtime, failed_window):
    calls = []

    async def search(query, *, news, news_range, limit):
        calls.append(news_range)
        if news_range == failed_window:
            raise SearchDegraded("No results with failed engines")
        return [
            NewsArticle(
                title="Apple opens a store", link="https://example.test/new", publish_time="just now"
            ),
            NewsArticle(
                title="Apple publishes results",
                link="https://example.test/old",
                publish_time="2 days ago",
            ),
        ]

    client.app.state.llm.services["stock_news"].web.search = search
    runtime.client.script.append(Turn('{"stories":[{"article_id":1,"summary":"Apple opens a store."}]}'))
    response = post_searxng(client, runtime)
    assert response.status_code == 200
    assert calls == ["week", None]
    assert response.json()["summaries"][0]["articles"][0]["link"] == "https://example.test/new"
    assert "Apple publishes results" not in runtime.client.calls[0]["messages"][1]["content"]


@pytest.mark.parametrize(
    "failure,windows",
    [(SearchDegraded, ["week", None]), (SearchUnavailable, ["week"])],
)
def test_news_search_outage_is_retryable_not_no_news(client, runtime, failure, windows):
    calls = []

    async def search(query, *, news, news_range, limit):
        calls.append(news_range)
        raise failure("sensitive upstream error")

    client.app.state.llm.services["stock_news"].web.search = search
    response = post_searxng(client, runtime)
    assert response.status_code == 503
    assert response.json() == {"detail": "News search unavailable"}
    assert calls == windows
    assert not runtime.client.calls


def throttled():
    return httpx.HTTPStatusError(
        "slow down", request=httpx.Request("GET", "https://example.test"), response=httpx.Response(429)
    )


def test_yahoo_and_searxng_share_a_summary_and_deduplicate_links(client, runtime, monkeypatch):
    import json

    calls = []

    def yahoo(symbol, max_news):
        calls.append((symbol, max_news))
        return [
            dict(web_story("https://example.test/?utm_campaign=yahoo", "Apple unveils new products"),
                 publish_time="just now"),
            dict(web_story("https://news.test/apple"), publish_time="just now"),
            dict(web_story("https://news.test/old", "Apple raises prices"), publish_time="3 days ago"),
            dict(web_story("https://news.test/other", "Another company raised prices"), publish_time="just now"),
            dict(web_story("javascript:invalid"), publish_time="just now"),
        ]

    monkeypatch.setattr("main.llm.services.stock_news.feeds.get_symbol_news", yahoo)
    runtime.client.script.append(Turn(
        '{"stories":[{"article_id":1,"summary":"Apple unveiled new products."},'
        '{"article_id":2,"summary":"Apple opened a factory."}]}'
    ))
    response = post_searxng(client, runtime)
    assert response.status_code == 200 and calls == [("AAPL", 10)]
    assert len(runtime.client.calls) == 1
    results = json.loads(runtime.client.calls[0]["messages"][1]["content"])["results"]
    assert [a["title"] for a in results] == ["Apple unveils new products", "Apple opens a new factory"]
    assert all("link" not in a for a in results)
    first, second = response.json()["summaries"][0]["articles"]
    assert first["link"] == "https://example.test/?utm_campaign=yahoo"
    assert first["search_sources"] == ["SearXNG", "Yahoo Finance"]
    assert second["search_sources"] == ["Yahoo Finance"]


def test_rate_limited_symbol_does_not_cancel_siblings_or_trigger_paid_calls(client, runtime, monkeypatch):
    async def search(*args, **kwargs):
        raise SearchUnavailable("MCP unavailable") from ExceptionGroup("transport", [throttled()])

    def yahoo(symbol, max_news):
        if symbol == "B":
            raise YFRateLimitError()
        return [dict(web_story("https://news.test/" + symbol), publish_time="just now")]

    monkeypatch.setattr("main.llm.services.stock_news.feeds.get_symbol_news", yahoo)
    client.app.state.llm.services["stock_news"].web.search = search
    runtime.providers = [runtime.providers[0].model_copy(update={"key": "local"})]
    runtime.client.script.extend([Turn('{"stories":[{"article_id":1,"summary":"A new factory opened."}]}')] * 2)
    response = client.post("/news/stock-summary", json={"symbols": ["A", "B", "C"]}, headers=headers())
    assert response.status_code == 200
    rows = response.json()["summaries"]
    assert [item["symbol"] for item in rows] == ["A", "B", "C"]
    assert [item["article_count"] for item in rows] == [1, 0, 1]
    assert all(row["rate_limited"] for row in rows)
    assert rows[0]["articles"][0]["search_sources"] == ["Yahoo Finance"]
    assert rows[1]["unavailable_searches"] == ["SearXNG", "Yahoo Finance"]
    assert "incomplete" in rows[1]["summary"] and len(runtime.client.calls) == 2


@pytest.mark.parametrize("source", ["yahoo", "web", "summary"])
def test_throttled_news_sources_and_models_are_nonfatal(client, runtime, monkeypatch, source):
    def yahoo(symbol, max_news):
        if source == "yahoo":
            raise YFRateLimitError()
        return []

    async def search(query, **kwargs):
        if source == "web" and kwargs["news_range"] is None:
            raise SearchUnavailable("Too many requests")
        return await Market().search(query, **kwargs)

    monkeypatch.setattr("main.llm.services.stock_news.feeds.get_symbol_news", yahoo)
    client.app.state.llm.services["stock_news"].web.search = search
    if source == "summary":
        runtime.client.script.extend([throttled(), throttled()])
    else:
        runtime.client.script.append(Turn('{"stories":[{"article_id":1,"summary":"Apple unveiled a product."}]}'))
    response = post_searxng(client, runtime)
    assert response.status_code == 200
    item = response.json()["summaries"][0]
    assert item["rate_limited"]
    if source == "summary":
        assert not item["articles"] and "incomplete" in item["summary"]
    else:
        assert item["articles"][0]["search_sources"] == ["SearXNG"]


def test_all_sources_throttled_still_returns_a_complete_group(client, runtime, monkeypatch):
    def yahoo(*args, **kwargs):
        raise YFRateLimitError()

    async def unavailable(*args, **kwargs):
        raise SearchDegraded("One engine failed with HTTP 429")

    monkeypatch.setattr("main.llm.services.stock_news.feeds.get_symbol_news", yahoo)
    client.app.state.llm.services["stock_news"].web.search = unavailable
    runtime.providers = [runtime.providers[0].model_copy(update={"key": "local"})]
    symbols = ["A", "B", "C"]
    response = client.post("/news/stock-summary", json={"symbols": symbols}, headers=headers())
    assert response.status_code == 200
    rows = response.json()["summaries"]
    assert [row["symbol"] for row in rows] == symbols
    assert all(row["rate_limited"] and not row["articles"] and "incomplete" in row["summary"] for row in rows)
    assert not runtime.client.calls


def test_rate_limited_openai_supplement_preserves_yahoo(client, runtime, combined_news, monkeypatch):
    post, _ = combined_news
    monkeypatch.setattr("main.llm.services.stock_news.feeds.get_symbol_news",
                        lambda *args, **kwargs: [web_story("https://news.test/apple")])

    async def complete(provider, *args, **kwargs):
        if provider.name == "openai":
            raise throttled()
        return Turn('{"stories":[{"article_id":1,"summary":"Apple opened a factory."}]}')

    monkeypatch.setattr(runtime.client, "complete", complete)
    response = post(status="no_news")
    assert response.status_code == 200
    item = response.json()["summaries"][0]
    assert item["rate_limited"] and item["unavailable_searches"] == ["OpenAI Web Search"]
    assert item["articles"][0]["search_sources"] == ["Yahoo Finance"]


@pytest.mark.parametrize("failed_window", ["week", None])
def test_one_successful_empty_search_and_one_degraded_is_no_news(client, runtime, failed_window):
    async def search(query, *, news, news_range, limit):
        if news_range == failed_window:
            raise SearchDegraded("No results with failed engines")
        return []

    client.app.state.llm.services["stock_news"].web.search = search
    response = post_searxng(client, runtime)
    assert response.status_code == 200
    assert response.json()["summaries"][0]["article_count"] == 0
    assert not runtime.client.calls


def test_errors_and_scope_boundaries(client, runtime):
    for path, body in [
        ("/llm/chat", CHAT),
        ("/llm/record-labels", {}),
        ("/llm/chat-record", CHAT),
        ("/news/stock-summary", {}),
    ]:
        assert client.post(path, json=body).status_code == 401
        assert client.post(path, headers=headers(expired=True), json=body).status_code == 401
        assert client.post(path, headers=headers("qdrant"), json=body).status_code == 403
    assert (
        client.post(
            "/llm/chat", json=dict(CHAT, includeRelatedRecords=None), headers=headers()
        ).status_code
        == 422
    )
    runtime.client.script.extend(
        [httpx.ConnectError("down"), httpx.ConnectError("down"), Turn("bad"), Turn("bad")]
    )
    assert client.post("/llm/chat", headers=headers(), json=CHAT).status_code == 503
    assert client.post("/llm/record-labels", headers=headers(), json={}).status_code == 500


def test_direct_qdrant_api_visibility(client):
    body = {"query_text": "plan"}
    assert client.post("/qdrant/query", json=body, headers=headers()).status_code == 403
    auth = headers("qdrant")
    for record, owner, public in [("1", "42", False), ("2", "44", True), ("3", "44", False)]:
        assert client.post(
            "/qdrant/upsert",
            headers=auth,
            json={"owner_user_id": owner, "record_id": record, "is_public": public, "text": "plan"},
        ).is_success
    hits = client.post("/qdrant/query", headers=auth, json=body).json()["results"]
    assert {hit["record_id"] for hit in hits} == {"1", "2"}


@pytest.mark.parametrize("admin", [False, "false"])
def test_llm_requires_admin_even_with_valid_scope(client, admin):
    for path in ("usage", "models", "health"):
        assert client.get("/llm/" + path, headers=headers(admin=admin)).status_code == 403
    for path in ("chat", "chat/stream", "chat-record"):
        assert client.post("/llm/" + path, json=CHAT, headers=headers(admin=admin)).status_code == 403


def test_chat_stream_keeps_uncited_answer_without_reset_or_regeneration(client, runtime, monkeypatch):
    import json

    answer = "Apple unveiled new products today."
    calls = []

    async def complete(provider, *args, emit):
        calls.append(provider.name)
        if len(calls) == 1:
            return Turn("", calls=[{
                "id": "search", "type": "function",
                "function": {"name": "searxng_web_search", "arguments": '{"query":"Apple news"}'},
            }])
        await emit({"type": "delta", "text": answer})
        return Turn(answer)

    monkeypatch.setattr(runtime.client, "complete", complete)
    response = client.post("/llm/chat/stream", headers=headers(), json={
        "messages": [{"role": "user", "content": "Apple news today"}]
    })
    events = [json.loads(line) for line in response.text.splitlines() if line]
    assert [event["type"] for event in events] == ["tool", "delta", "done"]
    assert events[-1]["reply"] == events[1]["text"] == answer
    assert len(calls) == 2


def test_stream_final_and_usage(client, runtime, tmp_path, monkeypatch):
    import json

    from main.llm.runtime.usage import UsageStore

    runtime.usage = UsageStore(tmp_path / "usage.db")
    runtime.providers = [p.model_copy(update={"key": p.name}) for p in runtime.providers]

    async def complete(provider, *args, emit):
        assert provider.name == "secondary"
        await emit({"type": "delta", "text": "Hello"})
        return Turn("Hello!", inputs=3, outputs=2)

    monkeypatch.setattr(runtime.client, "complete", complete)

    def post(model):
        return client.post("/llm/chat/stream", json={**CHAT, "model": model}, headers=headers())

    assert post("arbitrary").status_code == 400
    result = post("secondary")
    assert result.headers["content-type"].startswith("application/x-ndjson")
    events = [json.loads(line) for line in result.text.splitlines() if line]
    assert events[0] == {"type": "delta", "text": "Hello"}
    assert events[1]["type"] == "done" and events[1]["reply"] == "Hello!"
    row = client.get("/llm/usage?period=1", headers=headers()).json()["rows"][0]
    assert row["requested"] == row["model"] == "secondary"
    assert row["inputs"] == 3 and row["calls"] == 1
    assert client.get("/llm/usage?period=0", headers=headers()).status_code == 422


def test_health_checks_only_selected_model(client, runtime):
    runtime.providers = [p.model_copy(update={"key": p.name}) for p in runtime.providers]
    runtime.client.script.append(Turn('{"reply":"OK"}'))
    health = client.get("/llm/health?model=secondary", headers=headers()).json()
    assert health["available"] and len(health["providers"]) == 1
    assert [c["model"] for c in runtime.client.calls] == ["secondary"]
    assert client.get("/llm/health?model=unknown", headers=headers()).status_code == 400


def test_health_keeps_completed_probes_during_slow_cancellation(client, runtime):
    service = client.app.state.llm.services["health"]
    assert 2 * service.config.local_timeout < service.config.collection_timeout < service.config.deadline
    assert service.config.cloud_timeout < service.config.collection_timeout
    service.config = service.config.model_copy(update={"collection_timeout": 0.05, "deadline": 0.2})
    runtime.providers = [p.model_copy(update={"resolve_local_model": True}) for p in runtime.providers]
    calls = []

    async def complete(provider, *args):
        calls.append(provider.name)
        if provider.name == "primary":
            return Turn('{"reply":"OK"}')
        try:
            await asyncio.sleep(5)
        finally:
            await asyncio.sleep(0.3)

    runtime.client.complete = complete
    response = client.get("/llm/health?model=all", headers=headers())
    assert response.status_code == 200
    report = response.json()
    assert calls == ["primary", "secondary"]
    assert report["available"] and report["selected_provider"] == "primary"
    assert [p["detail"] for p in report["providers"]] == [None, "TimeoutError"]
    assert all(p["latency_ms"] >= 0 for p in report["providers"])


def test_local_probe_timeout_allows_the_backup_to_run(client, runtime):
    service = client.app.state.llm.services["health"]
    service.config = service.config.model_copy(update={"local_timeout": 0.03})
    runtime.providers = [p.model_copy(update={"resolve_local_model": True}) for p in runtime.providers]

    async def complete(provider, *args):
        if provider.name == "primary":
            await asyncio.sleep(5)
        return Turn('{"reply":"OK"}')

    runtime.client.complete = complete
    report = client.get("/llm/health?model=all", headers=headers()).json()
    assert report["available"] and report["selected_provider"] == "secondary"
    assert [p["detail"] for p in report["providers"]] == ["TimeoutError", None]


@pytest.mark.parametrize("limit", ["cloud_timeout", "deadline"])
def test_health_all_timeouts_return_structured_failure(client, runtime, limit):
    service = client.app.state.llm.services["health"]
    service.config = service.config.model_copy(update={limit: 0.03})

    async def complete(*args):
        await asyncio.sleep(5)

    runtime.client.complete = complete
    response = client.get("/llm/health?model=all", headers=headers())
    assert response.status_code == 200
    report = response.json()
    assert not report["available"] and report["selected_provider"] is None
    assert [p["detail"] for p in report["providers"]] == ["TimeoutError", "TimeoutError"]


def test_metadata_routes_do_not_load_encoder(client, monkeypatch):
    def unexpected_load():
        pytest.fail("Metadata operation loaded the encoder")

    monkeypatch.setattr(qe, "get_embed_model", unexpected_load)
    assert client.app.state.qdrant._client is None
    assert client.app.state.qdrant._model is None
    auth = headers("qdrant")
    body = {"record_id": "missing"}
    assert client.post("/qdrant/exists", json=body, headers=auth).json()["exists"] is False
    assert client.post("/qdrant/record-ids", json={}, headers=auth).json()["record_ids"] == []
    assert client.post("/qdrant/delete", json=body, headers=auth).is_success
    assert client.app.state.qdrant._model is None


@pytest.fixture
def combined_news(client, runtime, tmp_path, monkeypatch):
    import json

    from openai import AsyncOpenAI

    from main.llm.providers import load_provider_configs
    from main.llm.runtime.client import OpenAIClient
    from main.llm.runtime.usage import UsageStore

    monkeypatch.setenv("OPENAI_API_KEY", "fixture")
    monkeypatch.setenv("LLM_MODEL", "fixture-local")
    runtime.providers = load_provider_configs()
    runtime.client = OpenAIClient()
    runtime.usage = UsageStore(tmp_path / "news.db")
    requests = []
    replies = []

    async def empty_search(*args, **kwargs):
        return []

    client.app.state.llm.services["stock_news"].web.search = empty_search

    def handle(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json=replies.pop(0))

    for provider in runtime.providers:
        if provider.name == "openai":
            runtime.client.clients[provider] = AsyncOpenAI(
                api_key="fixture", http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle))
            )

    def reply(*, status="ok", stories=(), sources=(), calls=1, failed=False):
        search = dict(
            type="web_search_call", status="failed" if failed else "completed",
            action=dict(type="search", sources=[dict(type="url", url=link) for link in sources]),
        )
        replies.append(dict(
            status="completed",
            usage=dict(input_tokens=6000, output_tokens=500, total_tokens=6500,
                       input_tokens_details=dict(cached_tokens=0), output_tokens_details=dict(reasoning_tokens=0)),
            output=[*[dict(search, id=str(n)) for n in range(calls)], dict(
                type="message", role="assistant", content=[dict(
                    type="output_text", text=json.dumps(dict(status=status, stories=stories)), annotations=[]
                )]
            )],
        ))

    def post(*, routing=None, followup=None, **options):
        replies.clear()
        reply(**options)
        if followup is not None:
            reply(**followup)
        body = {"reporting_date": "2026-01-02", "routing": {"searchProvider": "combined", **(routing or {})}}
        return client.post("/news/stock-summary", json=body, headers=headers())

    return post, requests


def test_combined_topic_uses_the_phrase_once_without_instrument_fields(combined_news, monkeypatch):
    import json

    monkeypatch.setattr("main.llm.services.stock_news.service.get_default_news_symbols_from_file",
                        lambda: ["topic:gold price"])
    post, requests = combined_news
    link = "https://example.test/gold"
    result = post(sources=[link], stories=[dict(title="Gold price rises", summary="Gold prices rose.",
                  publisher="Example", link=link, publish_time="2026-01-02")])
    assert result.status_code == 200 and len(requests) == 1
    payload = json.loads(requests[0]["input"][1]["content"])
    assert payload["query"] == payload["topic"] == "gold price"
    assert "symbol" not in payload and "instrument" not in payload
    summary, = result.json()["summaries"]
    assert summary["symbol"] == "topic:gold price"
    assert summary["searched_with"] == ["SearXNG", "OpenAI Web Search"]
    assert summary["articles"][0]["link"] == link


def test_luna_news_checks_tool_sources_date_and_cost(client, combined_news, caplog):
    caplog.set_level("INFO", logger="uvicorn.error")
    post, requests = combined_news
    url = "https://example.test/apple"
    story = dict(title="Apple opens a new factory", summary="Apple opened a new factory in Texas.",
                 publisher="Example", link=url, publish_time="2026-01-02")
    response = post(followup={"status": "no_news"}, sources=[url, url + "/old"], stories=[
        story, story,
        dict(story, title="Apple previous earnings", link=url + "/old", publish_time="2026-01-01"),
        dict(story, title="Apple unrelated announcement", link="https://other.test/made-up"),
    ])
    assert response.status_code == 200
    assert len(requests) == 2
    body = requests[0]
    assert all(request["max_tool_calls"] == 1 for request in requests)
    assert body["model"] == "gpt-6-luna" and body["reasoning"] == {"effort": "low"}
    assert "rejected=" in caplog.text and "uncited" in caplog.text and "outside_date" in caplog.text
    assert url not in caplog.text
    assert body["tool_choice"] == "required" and body["tools"][0]["type"] == "web_search"
    assert body["include"] == ["web_search_call.action.sources"]
    assert "Apple Inc." in body["input"][1]["content"]
    assert body["text"]["format"]["strict"] and not body["store"]
    assert response.json()["summaries"][0]["articles"] == [dict(story, news_summary=story["summary"], search_sources=["OpenAI Web Search"])]
    row = client.get("/llm/usage", headers=headers()).json()["rows"][0]
    assert row["searches"] == 2 and row["search_cost"] == .02 and row["reserved"] == 0
    assert row["token_cost"] == pytest.approx(.0017)
    assert row["cost"] == pytest.approx(.0217)


@pytest.mark.parametrize("options", [
    {"status": "unavailable"}, {"status": "no_news", "failed": True},
    {"status": "no_news", "calls": 0}, {"status": "no_news", "calls": 3},
])
def test_failed_supplement_is_visibly_partial(combined_news, options):
    post, requests = combined_news
    response = post(**options)
    assert response.status_code == 200 and len(requests) == 1
    summary = response.json()["summaries"][0]
    assert summary["unavailable_searches"] == ["OpenAI Web Search"]
    assert summary["searched_with"] == ["SearXNG", "Yahoo Finance"]


def test_native_search_sol_empty_and_budget(client, combined_news):
    post, requests = combined_news
    route = dict(supplementalModel="gpt-6.2-sol", monthlyBudgetUsd=1)
    response = post(routing=route, status="no_news", followup={"status": "no_news"})
    assert response.status_code == 200 and response.json()["summaries"][0]["article_count"] == 0
    assert requests[0]["model"] == "gpt-6.2-sol"
    assert client.get("/llm/usage", headers=headers()).json()["rows"][0]["cost"] == pytest.approx(.054)
    blocked = post(routing=dict(route, monthlyBudgetUsd=0))
    assert blocked.json()["summaries"][0]["unavailable_searches"] == ["OpenAI Web Search (budget limit)"]
    assert post(routing=dict(route, supplementalModel="local")).status_code == 422
    assert post(routing=dict(route, searchProvider="openai")).status_code == 422
    assert len(requests) == 2


def test_sibling_budget_failure_settles_inflight_usage(client, runtime, combined_news):
    # One Luna search can reserve its full allowance. The second cannot start.
    calls = []

    async def complete(*args, **kwargs):
        calls.append(kwargs["web_search_limit"])
        await asyncio.sleep(.05)
        return Turn('{"status":"no_news","stories":[]}', inputs=1000, outputs=100, searches=1)

    runtime.client.complete = complete
    async def offline(*args, **kwargs):
        raise SearchUnavailable("offline")
    client.app.state.llm.services["stock_news"].web.search = offline
    response = client.post("/news/stock-summary", json={
        "symbols": ["AAPL", "MSFT"], "routing": {"searchProvider": "combined", "monthlyBudgetUsd": .03}
    }, headers=headers())
    assert response.status_code == 402 and calls == [1]
    row = client.get("/llm/usage", headers=headers()).json()["rows"][0]
    assert row["reserved"] == 0 and row["search_cost"] == .01


def test_news_budget_also_covers_searxng_cloud_summaries(client, combined_news):
    _, requests = combined_news
    client.app.state.llm.services["stock_news"].web.search = Market().search
    route = dict(primary="gpt-6-luna", fallback="none", searchProvider="searxng", monthlyBudgetUsd=0)
    response = client.post("/news/stock-summary", json={"routing": route}, headers=headers())
    assert response.status_code == 402 and requests == []


def web_story(link, title="Apple opens a new factory"):
    return dict(
        title=title, summary=title + " in Texas.", publisher="Example",
        link=link, publish_time="2026-01-02",
    )


@pytest.fixture
def news_with_local_story(client, runtime, combined_news, monkeypatch):
    async def search(*args, **kwargs):
        return [NewsArticle(**web_story("https://news.test/local"), engines=["Bing News"])]

    complete = runtime.client.complete

    async def generate(provider, *args, **kwargs):
        if provider.name == "openai":
            return await complete(provider, *args, **kwargs)
        return Turn('{"stories":[{"article_id":1,"summary":"Apple opened a factory."}]}',
                    inputs=100, outputs=10)

    client.app.state.llm.services["stock_news"].web.search = search
    monkeypatch.setattr(runtime.client, "complete", generate)
    return combined_news


def test_combined_search_merges_sources_and_credits_both(news_with_local_story):
    import json

    post, requests = news_with_local_story
    duplicate = "https://news.test/local?utm_source=openai"
    extra = "https://news.test/extra"
    response = post(
        sources=[duplicate, extra],
        stories=[web_story(duplicate), web_story(extra, "Apple announces quarterly earnings")],
    )
    assert response.status_code == 200
    assert len(requests) == 1 and requests[0]["model"] == "gpt-6-luna"
    assert json.loads(requests[0]["input"][1]["content"])["previous_headlines"] == [
        "Apple opens a new factory"
    ]
    summary = response.json()["summaries"][0]
    assert summary["searched_with"] == ["SearXNG", "Yahoo Finance", "OpenAI Web Search"]
    assert not summary["unavailable_searches"]
    first, second = summary["articles"]
    assert first["link"] == "https://news.test/local"
    assert first["search_sources"] == ["SearXNG (Bing News)", "OpenAI Web Search"]
    assert second["link"] == extra and second["search_sources"] == ["OpenAI Web Search"]


def test_duplicate_supplement_still_allows_a_broader_pass(news_with_local_story):
    post, requests = news_with_local_story
    local, extra = "https://news.test/local", "https://news.test/extra"
    response = post(
        sources=[local], stories=[web_story(local)],
        followup=dict(sources=[extra], stories=[web_story(extra, "Apple announces quarterly earnings")]),
    )
    assert response.status_code == 200 and len(requests) == 2
    assert [a["link"] for a in response.json()["summaries"][0]["articles"]] == [local, extra]


@pytest.mark.parametrize("routing", [
    {"searchProvider": "openai", "primary": "gpt-6-luna"},
    {"searchProvider": "searxng", "supplementalModel": "gpt-6-luna"},
    {"searchProvider": "combined", "supplementalModel": "local"},
])
def test_unsupported_search_modes_are_rejected(combined_news, routing):
    post, requests = combined_news
    assert post(routing=routing).status_code == 422
    assert not requests


def test_local_news_survives_paid_search_failure_and_can_run_without_it(news_with_local_story):
    post, requests = news_with_local_story
    for route, unavailable in [
        ({"searchProvider": "searxng"}, []),
        ({"monthlyBudgetUsd": 0}, ["OpenAI Web Search (budget limit)"]),
        ({}, ["OpenAI Web Search"]),
    ]:
        response = post(routing=route, status="unavailable")
        assert response.status_code == 200
        summary = response.json()["summaries"][0]
        assert summary["articles"][0]["news_summary"] == "Apple opened a factory."
        assert summary["searched_with"] == ["SearXNG", "Yahoo Finance"]
        assert summary["unavailable_searches"] == unavailable
    assert len(requests) == 1


def test_supplement_survives_searxng_failure(client, combined_news):
    async def offline(*args, **kwargs):
        raise SearchUnavailable("offline")

    client.app.state.llm.services["stock_news"].web.search = offline
    post, _ = combined_news
    url = "https://news.test/extra"
    response = post(sources=[url], stories=[web_story(url)], followup={"status": "no_news"})
    assert response.status_code == 200
    summary = response.json()["summaries"][0]
    assert summary["articles"][0]["search_sources"] == ["OpenAI Web Search"]
    assert summary["searched_with"] == ["Yahoo Finance", "OpenAI Web Search"]
    assert summary["unavailable_searches"] == ["SearXNG"]


def test_luna_empty_search_broadens_and_returns_original_citation(combined_news):
    import json

    post, requests = combined_news
    original = "https://news.test/article?id=77&utm_source=openai"
    story = web_story("https://NEWS.test:443/article/?id=77#ref")
    result = post(
        status="no_news",
        followup=dict(sources=[original], stories=[story, web_story("https://news.test/article?id=78")]),
    )
    assert result.status_code == 200
    assert len(requests) == 2
    first, second = [json.loads(body["input"][1]["content"]) for body in requests]
    assert first["query"] == "Apple Inc. business news" and second["query"] == "Apple"
    assert first["reporting_date"] == second["reporting_date"] == "2026-01-02"
    assert second["pass"] == "broader"
    assert [a["link"] for a in result.json()["summaries"][0]["articles"]] == [original]


def test_luna_stops_after_two_verified_events(combined_news):
    post, requests = combined_news
    urls = ["https://news.test/a", "https://news.test/b"]
    result = post(
        sources=urls,
        stories=[web_story(urls[0]), web_story(urls[1], "Apple announced quarterly earnings")],
    )
    assert result.status_code == 200 and len(requests) == 1
    assert result.json()["summaries"][0]["article_count"] == 2


def test_luna_combines_distinct_events_and_only_trusts_current_sources(combined_news):
    import json

    post, requests = combined_news
    a, b, c = ("https://news.test/" + name for name in "abc")
    result = post(
        sources=[a, c],
        stories=[web_story(a)],
        followup=dict(sources=[a, b], stories=[
            web_story(a), web_story(b, "Apple launches a new device"),
            web_story(c, "Apple expands its sales team"),
        ]),
    )
    assert result.status_code == 200 and len(requests) == 2
    assert json.loads(requests[1]["input"][1]["content"])["previous_headlines"] == [web_story(a)["title"]]
    assert [a["link"] for a in result.json()["summaries"][0]["articles"]] == [a, b]


@pytest.mark.parametrize("bad_link", [
    "https://fabricated.test/a", "https://news.test/b", "https://news.test/a?id=2",
    "https://news.test:9443/a", "https://name@news.test/a", "javascript:alert(1)",
])
def test_unverified_stories_never_pass_as_a_successful_empty_search(client, combined_news, bad_link):
    post, requests = combined_news

    async def offline(*args, **kwargs):
        raise SearchUnavailable("offline")

    client.app.state.llm.services["stock_news"].web.search = offline
    result = post(
        stories=[web_story(bad_link)], sources=["https://news.test/a"],
        followup={"status": "no_news"},
    )
    assert result.status_code == 503 and len(requests) == 2


@pytest.mark.parametrize("budget", [.03, 1])
def test_luna_preserves_verified_story_when_broader_pass_fails_or_is_over_budget(combined_news, budget):
    post, requests = combined_news
    url = "https://news.test/apple"
    result = post(
        routing={"monthlyBudgetUsd": budget}, sources=[url], stories=[web_story(url)],
        followup={"status": "unavailable"},
    )
    assert result.status_code == 200
    assert len(requests) == (1 if budget == .03 else 2)
    assert result.json()["summaries"][0]["articles"][0]["link"] == url


def test_searxng_local_auto_never_calls_cloud_when_local_unavailable(client, runtime, monkeypatch):
    from main.llm.providers import load_provider_configs

    monkeypatch.setenv("OPENAI_API_KEY", "fixture")
    monkeypatch.setenv("LLM_MODEL", "first-local")
    monkeypatch.setenv("LLM_FALLBACK_MODEL", "other-local")
    runtime.providers = load_provider_configs()
    runtime.client.script.extend([httpx.ConnectError("down"), httpx.ConnectError("down")])
    result = client.post(
        "/news/stock-summary",
        json={"routing": {"searchProvider": "searxng", "fallback": "auto"}},
        headers=headers(),
    )
    assert result.status_code == 503
    assert [request["model"] for request in runtime.client.calls] == ["first-local", "other-local"]
