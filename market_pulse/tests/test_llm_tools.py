import asyncio
from datetime import datetime, timedelta, timezone

from main.llm.tools import QdrantRecordSearch, create_qdrant_search_tool


def test_qdrant_search_uses_only_authenticated_user_identity(monkeypatch):
    captured = {}

    def fake_search(**kwargs):
        captured.update(kwargs)
        return [{
            "record_id": "48",
            "title": "AAPL plan",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "modified_at": datetime.now(timezone.utc).isoformat(),
            "score": 0.81,
            "chunk_text": "Hold through earnings.",
        }]

    monkeypatch.setattr(
        "main.llm.tools.qe.search_record_ids_by_similarity",
        fake_search,
    )

    result = QdrantRecordSearch(object(), object()).search(
        user_id="authenticated-user",
        queries=["AAPL"],
        limit=5,
    )

    assert captured["user_id"] == "authenticated-user"
    assert result["records"][0]["record_id"] == "48"


def test_qdrant_search_filters_old_low_score_records_unless_history_requested(monkeypatch):
    old_date = (datetime.now(timezone.utc) - timedelta(days=200)).isoformat()

    def fake_search(**kwargs):
        return [{
            "record_id": "7",
            "title": "Old plan",
            "created_at": old_date,
            "modified_at": old_date,
            "score": 0.6,
            "chunk_text": "Historical decision.",
        }]

    monkeypatch.setattr(
        "main.llm.tools.qe.search_record_ids_by_similarity",
        fake_search,
    )
    search = QdrantRecordSearch(object(), object())

    current = search.search(user_id="42", queries=["plan"], limit=5)
    historical = search.search(user_id="42", queries=["historical plan"], limit=5)

    assert current["records"] == []
    assert historical["records"][0]["possibly_outdated"] is True


def test_qdrant_tool_allows_only_one_search_call():
    class FakeSearch:
        def search(self, **kwargs):
            return {"queries": kwargs["queries"], "records": []}

    async def invoke_twice():
        tool = create_qdrant_search_tool(user_id="42", search=FakeSearch())
        first = await tool.ainvoke({"queries": ["AAPL"], "limit": 5})
        second = await tool.ainvoke({"queries": ["MSFT"], "limit": 5})
        return first, second

    first, second = asyncio.run(invoke_twice())

    assert first["queries"] == ["AAPL"]
    assert second == {"error": "search_records may be called only once per request"}
