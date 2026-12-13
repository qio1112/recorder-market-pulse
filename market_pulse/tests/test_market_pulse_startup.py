"""Regression checks for container and lazy vector initialization."""

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest
from qdrant_client import QdrantClient

from main.llm import qdrant_embeddings as qe

ROOT = Path(__file__).resolve().parents[1]


def test_restart_checks_yfinance_even_if_requirements_have_not_changed(tmp_path):
    # Fake only the pip command. The entrypoint runs the actual fingerprint logic.
    venv = tmp_path / "temporary venv"
    python = venv / "bin/python"
    python.parent.mkdir(parents=True)
    python.write_text("""#!/bin/bash
if [[ "$1" == "-m" && "$2" == "pip" ]]; then
    echo "$@" >> "$CALLS"
    [[ "$*" == *"-r "* && "$FAIL_INSTALL" == "1" ]] && exit 9
    exit 0
fi
exec "$REAL_PYTHON" "$@"
""")
    python.chmod(0o755)
    requirements = tmp_path / "requirements.txt"
    requirements.write_text("yfinance\n")
    calls = tmp_path / "calls"

    def start(fail=False):
        result = subprocess.run(
            ["bash", str(ROOT / "docker-entrypoint.sh"), "true"],
            env=dict(
                os.environ,
                MARKET_PULSE_VENV_PATH=str(venv),
                MARKET_PULSE_REQUIREMENTS_FILE=str(requirements),
                CALLS=str(calls),
                REAL_PYTHON=sys.executable,
                FAIL_INSTALL=str(int(fail)),
            ),
            capture_output=True,
            text=True,
        )
        assert result.returncode == (9 if fail else 0), result.stderr

    start()
    start()
    requirements.write_text("yfinance\nqdrant-client==1.18.0\n")
    start(fail=True)
    start()
    start()
    commands = calls.read_text().splitlines()
    assert ["upgrade" if "--upgrade yfinance" in c else "install" for c in commands] == [
        "install",
        "upgrade",
        "upgrade",
        "install",
        "install",
        "upgrade",
        "upgrade",
    ]


def test_concurrent_warmup_and_queries_share_one_model(monkeypatch):
    resources = qe.QdrantResources(client=object())
    started, release = Event(), Event()
    calls = []
    model = object()

    def load():
        calls.append(1)
        started.set()
        assert release.wait(3)
        return model

    monkeypatch.setattr(qe, "get_embed_model", load)
    with ThreadPoolExecutor(max_workers=6) as pool:
        warmup = pool.submit(resources.warm_up)
        assert started.wait(3)
        futures = [pool.submit(lambda: resources.model) for _ in range(4)]
        metadata = pool.submit(lambda: resources.client)
        assert metadata.result(timeout=1) is resources.client
        release.set()
        warmup.result()
        assert all(task.result() is model for task in futures)
    assert len(calls) == 1


def test_failed_warmup_can_retry(monkeypatch):
    resources = qe.QdrantResources()

    def offline():
        raise OSError("Unavailable")

    monkeypatch.setattr(qe, "get_embed_model", offline)
    resources.warm_up()
    model = object()
    monkeypatch.setattr(qe, "get_embed_model", lambda: model)
    assert resources.model is model


def test_mismatched_collection_is_rejected_before_deleting_old_vectors():
    from qdrant_client.http.models import PointStruct

    db = QdrantClient(":memory:")
    try:
        qe.ensure_collection(db, qe.COLLECTION, 2)
        db.upsert(qe.COLLECTION, [PointStruct(id=7, vector=[1.0, 0.0], payload={"record_id": "old"})])

        class ChangedEncoder:
            def get_sentence_embedding_dimension(self):
                return 3

        with pytest.raises(ValueError, match="3-dimensional cosine"):
            qe.upsert_vectors_by_record_id(
                qdrant=db,
                embed_model=ChangedEncoder(),
                record_id="old",
                owner_user_id="a",
                is_public=False,
                text="new",
            )
        assert qe.record_exists(qdrant=db, record_id="old")
    finally:
        db.close()


def test_model_cache_misses_fetch_only_pinned_revision_and_hits_are_offline(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from unittest.mock import Mock

    encoder = Mock()
    encoder.return_value.get_sentence_embedding_dimension.return_value = 1024
    monkeypatch.setattr(qe, "EMBED_MODEL_CACHE_DIR", str(tmp_path))
    monkeypatch.setitem(
        sys.modules,
        "torch",
        SimpleNamespace(backends=SimpleNamespace(), cuda=SimpleNamespace(is_available=lambda: False)),
    )
    monkeypatch.setitem(
        sys.modules, "sentence_transformers", SimpleNamespace(SentenceTransformer=encoder)
    )

    qe.get_embed_model()
    encoder.assert_called_once_with(
        "BAAI/bge-m3", revision=qe.EMBED_MODEL_REVISION, device="cpu", cache_folder=str(tmp_path)
    )
    snapshot = tmp_path / "models--BAAI--bge-m3" / "snapshots" / qe.EMBED_MODEL_REVISION
    (snapshot / "1_Pooling").mkdir(parents=True)
    for item in (
        "config.json",
        "modules.json",
        "1_Pooling/config.json",
        "tokenizer.json",
        "tokenizer_config.json",
        "pytorch_model.bin",
    ):
        (snapshot / item).touch()
    encoder.reset_mock()
    qe.get_embed_model()
    encoder.assert_called_once_with(str(snapshot), device="cpu", local_files_only=True)
