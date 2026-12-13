"""Qdrant embedding and record-search helpers for LLM workflows."""

from __future__ import annotations

import logging
import uuid
from pathlib import Path
from threading import Lock
from time import monotonic
from typing import TYPE_CHECKING, Any, Optional

from main.utils.path_utils import get_resources_path

if TYPE_CHECKING:
    from qdrant_client import QdrantClient
    from qdrant_client.http.models import Filter
    from sentence_transformers import SentenceTransformer

log = logging.getLogger("uvicorn.error")

QDRANT_URL = "http://qdrant:6333"
COLLECTION = "records_chunks"
EMBED_MODEL_NAME = "BAAI/bge-m3"
EMBED_MODEL_REVISION = "5617a9f61b028005a4858fdac845db406aefb181"
EMBED_DIMENSION = 1024
EMBED_MODEL_CACHE_DIR = get_resources_path("models", "sentence_transformers")

# Keep chunks small enough for focused semantic matches.
CHUNK_WORDS = 60
CHUNK_OVERLAP = 10


class QdrantResources:
    """One client and one encoder per app, initialized independently in worker threads."""

    def __init__(self, client=None, model=None):
        self._client = client
        self._model = model
        self._client_lock = Lock()
        self._model_lock = Lock()

    @property
    def client(self) -> QdrantClient:
        with self._client_lock:
            if self._client is None:
                self._client = get_qdrant_client()
            return self._client

    @property
    def model(self) -> SentenceTransformer:
        with self._model_lock:
            if self._model is None:
                started = monotonic()
                self._model = get_embed_model()
                log.info("Loaded %s in %.2fs", EMBED_MODEL_NAME, monotonic() - started)
            return self._model

    def warm_up(self):
        try:
            _ = self.model
        except Exception:
            # Keep metadata and non-vector APIs available. The next embedding request can retry.
            log.exception("Embedding warm-up failed")

    def close(self):
        if self._client is not None:
            self._client.close()


def ensure_collection(client: QdrantClient, collection: str, vector_dim: int) -> None:
    """Check the vector format before replacing any existing record chunks."""
    from qdrant_client.http.models import Distance, VectorParams

    if not client.collection_exists(collection):
        client.create_collection(
            collection_name=collection,
            vectors_config=VectorParams(size=vector_dim, distance=Distance.COSINE),
        )
        return
    vectors = client.get_collection(collection).config.params.vectors
    if (
        not isinstance(vectors, VectorParams)
        or vectors.size != vector_dim
        or vectors.distance != Distance.COSINE
    ):
        raise ValueError(f"Expected {vector_dim}-dimensional cosine vectors in {collection}")


def embed_text(model: SentenceTransformer, text: str) -> list[float]:
    vec = model.encode(text, normalize_embeddings=True)
    return vec.astype("float32").tolist()


def chunk_by_words(text: str, chunk_words: int, overlap_words: int) -> list[str]:
    if chunk_words <= 0:
        raise ValueError("chunk_words must be > 0")
    if not 0 <= overlap_words < chunk_words:
        raise ValueError("overlap_words must be >= 0 and < chunk_words")

    words = text.split()
    if not words:
        return []

    step = chunk_words - overlap_words
    chunks: list[str] = []
    i = 0
    while i < len(words):
        chunk = " ".join(words[i : i + chunk_words])
        chunks.append(chunk)
        i += step
    return chunks


def _acl_filter(user_id: str) -> Filter:
    from qdrant_client.http.models import FieldCondition, Filter, MatchValue

    # A record is searchable by its owner or when marked public.
    return Filter(
        should=[
            FieldCondition(key="owner_user_id", match=MatchValue(value=user_id)),
            FieldCondition(key="is_public", match=MatchValue(value=True)),
        ]
    )


def search_top_k(
    client: QdrantClient,
    collection: str,
    query_vector: list[float],
    user_id: str,
    limit: int = 20,
) -> list[Any]:
    """Return top-K nearest points (chunks) to the query vector."""
    return client.query_points(
        collection_name=collection,
        query=query_vector,
        query_filter=_acl_filter(user_id),
        limit=limit,
        with_payload=True,
        with_vectors=False,
    ).points


def search_distinct_record_ids(
    client: QdrantClient,
    collection: str,
    query_vector: list[float],
    user_id: str,
    limit: int = 20,
) -> list[str]:
    hits = search_top_k(client, collection, query_vector, user_id=user_id, limit=limit)

    # Keep the strongest matching chunk for each record.
    best_scores: dict[str, float] = {}
    for h in hits:
        payload = h.payload or {}
        record_id = payload.get("record_id")
        if not record_id:
            continue
        if record_id not in best_scores or h.score > best_scores[record_id]:
            best_scores[record_id] = h.score

    sorted_records = sorted(best_scores.items(), key=lambda x: x[1], reverse=True)
    return [record_id for record_id, _ in sorted_records[:limit]]


def get_qdrant_client() -> QdrantClient:
    from qdrant_client import QdrantClient

    client = QdrantClient(url=QDRANT_URL)
    try:
        # A fresh database must also support metadata requests before the first upsert.
        ensure_collection(client, COLLECTION, EMBED_DIMENSION)
    except Exception:
        client.close()
        raise
    return client


def get_embed_model() -> SentenceTransformer:
    import torch
    from sentence_transformers import SentenceTransformer

    device = "cpu"
    if hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
        device = "mps"
    elif torch.cuda.is_available():
        device = "cuda"

    cache = Path(EMBED_MODEL_CACHE_DIR)
    cache.mkdir(parents=True, exist_ok=True)
    snapshot = (
        cache / ("models--" + EMBED_MODEL_NAME.replace("/", "--")) / "snapshots" / EMBED_MODEL_REVISION
    )
    # Loading a local directory avoids Hub metadata and adapter checks. Never fall back
    # to a different model or to mean pooling if the modules file is missing.
    required = (
        "config.json",
        "modules.json",
        "1_Pooling/config.json",
        "tokenizer.json",
        "tokenizer_config.json",
    )
    cached = all((snapshot / f).is_file() for f in required) and any(
        (snapshot / f).is_file() for f in ("pytorch_model.bin", "model.safetensors")
    )
    if cached:
        model = SentenceTransformer(str(snapshot), device=device, local_files_only=True)
    else:
        log.info("Fetching %s revision %s into the model cache", EMBED_MODEL_NAME, EMBED_MODEL_REVISION)
        model = SentenceTransformer(
            EMBED_MODEL_NAME, revision=EMBED_MODEL_REVISION, device=device, cache_folder=str(cache)
        )
    if model.get_sentence_embedding_dimension() != EMBED_DIMENSION:
        raise ValueError("Unexpected BGE-M3 embedding dimension")
    return model


def search_record_ids_by_similarity(
    *,
    qdrant: QdrantClient,
    embed_model: SentenceTransformer,
    user_id: str,
    query_text: str,
    limit: int = 20,
    collection: str = COLLECTION,
    similarity_threshold: Optional[float] = None,
) -> list[dict[str, Any]]:
    """Return top hits with record metadata and stored chunk text.

    Each item: {"record_id", "chunk_text", "owner_user_id", "is_public", "score"}.
    """
    vector_dim = embed_model.get_sentence_embedding_dimension()
    ensure_collection(qdrant, collection, vector_dim)

    query_vector = embed_text(embed_model, query_text)
    hits = search_top_k(
        qdrant,
        collection,
        query_vector,
        user_id=user_id,
        limit=limit,
    )

    results: list[dict[str, Any]] = []
    for h in hits:
        payload = h.payload or {}
        if similarity_threshold is not None and h.score is not None and h.score < similarity_threshold:
            continue
        results.append(
            {
                "record_id": payload.get("record_id"),
                "chunk_text": payload.get("text"),
                "owner_user_id": payload.get("owner_user_id"),
                "is_public": payload.get("is_public"),
                "score": h.score,
                "title": payload.get("title"),
                "created_at": payload.get("created_at"),
                "modified_at": payload.get("modified_at"),
            }
        )
    return results


def delete_vectors_by_record_id(
    *,
    qdrant: QdrantClient,
    record_id: str,
    collection: str = COLLECTION,
) -> None:
    from qdrant_client.http.models import (
        FieldCondition,
        Filter,
        FilterSelector,
        MatchValue,
    )

    record_filter = Filter(must=[FieldCondition(key="record_id", match=MatchValue(value=record_id))])
    qdrant.delete(
        collection_name=collection,
        points_selector=FilterSelector(filter=record_filter),
        wait=True,
    )


def upsert_vectors_by_record_id(
    *,
    qdrant: QdrantClient,
    embed_model: SentenceTransformer,
    record_id: str,
    owner_user_id: str,
    is_public: bool,
    text: str,
    labels: list[str] | None = None,
    title: str | None = None,
    created_at: str | None = None,
    modified_at: str | None = None,
    chunk_words: int = CHUNK_WORDS,
    chunk_overlap: int = CHUNK_OVERLAP,
    collection: str = COLLECTION,
) -> list[str]:
    """Create or replace vectors for a record_id."""
    from qdrant_client.http.models import PointStruct

    labels = labels or []

    vector_dim = embed_model.get_sentence_embedding_dimension()
    ensure_collection(qdrant, collection, vector_dim)

    # Replace old chunks so metadata and visibility stay in sync.
    delete_vectors_by_record_id(qdrant=qdrant, record_id=record_id, collection=collection)

    chunks = chunk_by_words(text, chunk_words, chunk_overlap)
    if not chunks:
        return []

    point_ids: list[str] = []
    for chunk_id, chunk_text in enumerate(chunks):
        vector = embed_text(embed_model, chunk_text)
        point_id = str(uuid.uuid4())
        point = PointStruct(
            id=point_id,
            vector=vector,
            payload={
                "record_id": record_id,
                "chunk_id": chunk_id,
                "labels": labels,
                "owner_user_id": owner_user_id,
                "is_public": is_public,
                "text": chunk_text,
                "title": title,
                "created_at": created_at,
                "modified_at": modified_at,
            },
        )
        qdrant.upsert(collection_name=collection, points=[point])
        point_ids.append(point_id)

    return point_ids


def record_exists(
    *,
    qdrant: QdrantClient,
    record_id: str,
    collection: str = COLLECTION,
) -> bool:
    """Return True if any vector for the record_id exists."""
    from qdrant_client.http.models import FieldCondition, Filter, MatchValue

    record_filter = Filter(must=[FieldCondition(key="record_id", match=MatchValue(value=record_id))])
    resp = qdrant.count(
        collection_name=collection,
        count_filter=record_filter,
        exact=True,
    )
    return bool(getattr(resp, "count", 0))


def list_record_ids(
    *,
    qdrant: QdrantClient,
    collection: str = COLLECTION,
    page_size: int = 256,
) -> list[str]:
    """Return distinct record_id payload values currently present in Qdrant."""
    existing = {c.name for c in qdrant.get_collections().collections}
    if collection not in existing:
        return []

    record_ids: set[str] = set()
    offset = None
    while True:
        points, offset = qdrant.scroll(
            collection_name=collection,
            limit=page_size,
            offset=offset,
            with_payload=True,
            with_vectors=False,
        )
        for point in points:
            payload = point.payload or {}
            record_id = payload.get("record_id")
            if record_id is not None:
                record_ids.add(str(record_id))
        if offset is None:
            break
    return sorted(record_ids)
