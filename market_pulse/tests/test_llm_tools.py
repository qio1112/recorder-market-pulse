import asyncio
from datetime import datetime, timedelta, timezone

from main.llm.qdrant_embeddings import QdrantResources
from main.llm.tools.record_search import QdrantRecordSearch, create_qdrant_search_tool


def test_qdrant_search_uses_only_authenticated_user_identity(monkeypatch):
    captured = {}

    def fake_search(**kwargs):
        captured.update(kwargs)
        return [
            {
                "record_id": "48",
                "title": "AAPL plan",
                "created_at": datetime.now(timezone.utc).isoformat(),
                "modified_at": datetime.now(timezone.utc).isoformat(),
                "score": 0.81,
                "chunk_text": "Hold through earnings.",
            }
        ]

    monkeypatch.setattr(
        "main.llm.tools.record_search.qe.search_record_ids_by_similarity",
        fake_search,
    )

    result = QdrantRecordSearch(QdrantResources(object(), object())).search(
        user_id="authenticated-user",
        queries=["AAPL"],
        limit=5,
    )

    assert captured["user_id"] == "authenticated-user"
    assert result["records"][0]["record_id"] == "48"


def test_qdrant_search_filters_old_low_score_records_unless_history_requested(monkeypatch):
    old_date = (datetime.now(timezone.utc) - timedelta(days=200)).isoformat()

    def fake_search(**kwargs):
        return [
            {
                "record_id": "7",
                "title": "Old plan",
                "created_at": old_date,
                "modified_at": old_date,
                "score": 0.6,
                "chunk_text": "Historical decision.",
            }
        ]

    monkeypatch.setattr(
        "main.llm.tools.record_search.qe.search_record_ids_by_similarity",
        fake_search,
    )
    search = QdrantRecordSearch(QdrantResources(object(), object()))

    current = search.search(user_id="42", queries=["plan"], limit=5)
    historical = search.search(user_id="42", queries=["historical plan"], limit=5)

    assert current["records"] == []
    assert historical["records"][0]["possibly_outdated"] is True


def test_real_qdrant_adapter_filters_and_bounds_per_request():
    import numpy as np
    from qdrant_client import QdrantClient

    from main.llm import qdrant_embeddings as qe
    from main.llm.schemas import SearchRecordsInput

    class Embedding:
        def encode(self, *args, **kwargs):
            return np.array([1.0, 0.0])

        def get_sentence_embedding_dimension(self):
            return 2

    db, model = QdrantClient(":memory:"), Embedding()
    try:
        for rid, owner, public in [("1", "a", False), ("2", "b", True), ("3", "b", False)]:
            qe.upsert_vectors_by_record_id(
                qdrant=db,
                embed_model=model,
                record_id=rid,
                owner_user_id=owner,
                is_public=public,
                text="text" * 500,
            )
        search = QdrantRecordSearch(QdrantResources(db, model))

        async def run(user):
            tool = create_qdrant_search_tool(user_id=user, search=search)
            result = await tool.execute(SearchRecordsInput(queries=["Apple", "Apple"]))
            assert tool.limit == 1 and result.queries == ["Apple"]
            assert all(len(record.text) <= 850 for record in result.records)
            return {record.record_id for record in result.records}

        assert asyncio.run(run("a")) == {"1", "2"}
        assert asyncio.run(run("b")) == {"2", "3"}
    finally:
        db.close()
