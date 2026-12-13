"""Authenticated, bounded record retrieval."""

from __future__ import annotations

import asyncio
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from pydantic import BaseModel

from main.llm import qdrant_embeddings as qe
from main.llm.runtime.contracts import Tool
from main.llm.schemas import RecordChunk, SearchRecordsInput

DEFAULT_THRESHOLD = 0.45
OLD_RECORD_HIGH_SCORE = 0.72
RECENT_DAYS = 120
MAX_CHUNK_CHARS = 850
MAX_CONTEXT_CHARS = 9000
HISTORICAL_QUERY_PATTERN = re.compile(
    r"\b(older|old|historical|history|archive|archived|past|previous|before|from \d{4}|in \d{4}|\d{4})\b",
    re.IGNORECASE,
)


def _parse_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


class QdrantRecordSearch:
    def __init__(self, resources: qe.QdrantResources, *, collection: str = qe.COLLECTION):
        self.resources = resources
        self.collection = collection

    def search(self, *, user_id: str, queries: list[str], limit: int) -> dict[str, Any]:
        normalized_queries = list(dict.fromkeys(q.strip() for q in queries if q.strip()))[:5]
        result_sets = [self._search_one(user_id, query, limit) for query in normalized_queries]
        merged: dict[str, dict[str, Any]] = {}
        for depth in range(limit):
            added = False
            for results in result_sets:
                if depth >= len(results):
                    continue
                item = results[depth]
                key = f"{item['record_id']}\n{item['text']}"
                if key not in merged:
                    merged[key] = item
                    added = True
                    if len(merged) >= limit:
                        break
            if len(merged) >= limit or not added:
                break
        return {"queries": normalized_queries, "records": list(merged.values())}

    def _search_one(self, user_id: str, query: str, limit: int) -> list[dict[str, Any]]:
        hits = qe.search_record_ids_by_similarity(
            qdrant=self.resources.client,
            embed_model=self.resources.model,
            user_id=user_id,
            query_text=query,
            limit=max(limit * 2, limit),
            collection=self.collection,
            similarity_threshold=DEFAULT_THRESHOLD,
        )
        include_old = bool(HISTORICAL_QUERY_PATTERN.search(query))
        cutoff = datetime.now(timezone.utc) - timedelta(days=RECENT_DAYS)
        records: list[dict[str, Any]] = []
        for hit in hits:
            modified_at = _parse_datetime(hit.get("modified_at"))
            created_at = _parse_datetime(hit.get("created_at"))
            effective_date = modified_at or created_at
            is_old = bool(effective_date and effective_date < cutoff)
            score = hit.get("score")
            if is_old and not include_old and (score is None or score < OLD_RECORD_HIGH_SCORE):
                continue
            records.append(
                {
                    "record_id": str(hit.get("record_id") or ""),
                    "title": str(hit.get("title") or f"Record {hit.get('record_id')}"),
                    "created_at": created_at.isoformat() if created_at else None,
                    "modified_at": modified_at.isoformat() if modified_at else None,
                    "score": score,
                    "possibly_outdated": is_old,
                    "text": str(hit.get("chunk_text") or "")[:MAX_CHUNK_CHARS],
                }
            )
        records.sort(key=lambda item: (item["modified_at"] or "", item["score"] or 0), reverse=True)
        return records[:limit]


class RecordSearchUnavailable(RuntimeError):
    pass


class RecordResults(BaseModel):
    queries: list[str]
    records: list[RecordChunk]


def create_qdrant_search_tool(*, user_id: str, search: QdrantRecordSearch) -> Tool:
    async def search_records(args: SearchRecordsInput) -> RecordResults:
        try:
            result = await asyncio.to_thread(
                search.search, user_id=user_id, queries=args.queries, limit=args.limit
            )
        except Exception as exc:
            raise RecordSearchUnavailable("Record search unavailable") from exc
        total_chars = 0
        bounded = []
        for record in result["records"]:
            size = len(record["text"])
            if total_chars + size > MAX_CONTEXT_CHARS:
                break
            bounded.append(record)
            total_chars += size
        result["records"] = bounded
        return RecordResults.model_validate(result)

    return Tool(
        "search_records",
        "Search Recorder once with 1-5 focused queries. Cite returned record_id values.",
        SearchRecordsInput,
        search_records,
        private=True,
    )
