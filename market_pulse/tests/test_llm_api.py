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

from main.data_source.instrument_profile import Profile
from main.llm import qdrant_embeddings as qe
from main.llm.registry import build_registry
from main.llm.runtime.contracts import Turn
from main.llm.schemas import NewsArticle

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


def test_all_routes_and_aliases(client, runtime):
    runtime.client.script.extend(
        [
            Turn("OK"),
            Turn('{"labels":["Apple"]}'),
            Turn('{"title":"Review","summary":"Reviewed plans.","labels":[]}'),
            Turn('{"stories":[{"article_id":1,"summary":"New Apple products."}]}'),
            Turn('{"reply":"OK"}'),
            Turn('{"reply":"OK"}'),
        ]
    )
    assert client.post("/llm/chat", json=CHAT, headers=headers()).json() == {
        "reply": "OK",
        "toolUsages": [],
        "provider": "primary",
        "model": "primary",
    }
    labels = client.post(
        "/llm/record-labels", json={"maxLabels": 1, "content": "Apple"}, headers=headers()
    )
    assert labels.json() == {"labels": ["APPLE"]}
    assert client.post("/llm/chat-record", json=CHAT, headers=headers()).json()["source"] == "llm_chat"
    assert client.get("/news/symbols").status_code == 401
    assert client.get("/news/symbols", headers=headers()).json() == ["AAPL"]
    news = client.post("/news/stock-summary", json={}, headers=headers()).json()
    assert set(news) == {"generated_at", "summaries", "provider", "model"}
    summary = news["summaries"][0]
    assert summary["symbol"] == "AAPL" and summary["article_count"] == 1
    assert summary["instrument_resolved"] is True
    assert summary["articles"][0]["news_summary"] == "New Apple products."
    assert set(summary["articles"][0]) == {
        "news_summary",
        "title",
        "link",
        "summary",
        "publish_time",
        "publisher",
    }
    health = client.get("/llm/health", headers=headers()).json()
    assert health["selected_provider"] == "primary" and len(health["providers"]) == 2
    assert client.get("/health").json() == {"status": "ok"}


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
