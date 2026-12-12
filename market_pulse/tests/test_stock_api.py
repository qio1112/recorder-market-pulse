from datetime import date, datetime
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from main.api import stock_api
from main.data_source import data_source


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(stock_api.router)
    with TestClient(app) as client:
        yield client


def mock_cnn_response(monkeypatch, payload):
    response = SimpleNamespace(raise_for_status=lambda: None, json=lambda: payload)
    monkeypatch.setattr(data_source.requests, "get", lambda *args, **kwargs: response)


def test_most_recent_trade_date_uses_latest_spx_trade_day(monkeypatch):
    monkeypatch.setattr(
        stock_api,
        "get_most_recent_trade_date_yf",
        lambda: "2026-07-17",
    )

    response = stock_api.most_recent_trade_date()

    assert response.trade_date == date(2026, 7, 17)


@pytest.mark.parametrize(
    ("observed_at", "trade_date"),
    [
        ("2026-11-27T00:00:00+00:00", "2026-11-27"),
        ("2026-11-28T00:01:00+00:00", "2026-11-27"),
    ],
)
def test_fear_greed_exposes_score_and_trade_date_without_updating_file(
    client, monkeypatch, tmp_path, observed_at, trade_date
):
    timestamp = datetime.fromisoformat(observed_at)
    mock_cnn_response(
        monkeypatch,
        {"fear_and_greed_historical": {"data": [{"x": timestamp.timestamp() * 1000, "y": 24.8857}]}},
    )
    history_file = tmp_path / "fear_greed_index_cnn.txt"
    monkeypatch.setattr(data_source, "get_resources_path", lambda *parts: history_file)

    response = client.get("/fear-greed-index?update_file=false")
    assert response.status_code == 200
    legacy_timestamp = timestamp.astimezone().replace(tzinfo=None)
    assert response.json() == {
        "value": f"{legacy_timestamp}, 24.89",
        "file_updated": False,
        "trade_date": trade_date,
        "score": 24.8857,
    }
    assert not history_file.exists()

    legacy_response = client.get("/fear-greed-index")
    assert legacy_response.json()["file_updated"] is True
    assert history_file.read_text() == f"{legacy_timestamp}, 24.89\n"


@pytest.mark.parametrize(
    ("observed_at", "trade_date"),
    [
        ("2026-11-27T15:05:00Z", "2026-11-27"),
        ("2026-11-28T00:00:00+00:00", "2026-11-27"),
    ],
)
def test_fear_greed_current_uses_headline_reading_and_eastern_date(client, monkeypatch, observed_at, trade_date):
    mock_cnn_response(
        monkeypatch,
        {
            "fear_and_greed": {"timestamp": observed_at, "score": 36.25},
            "fear_and_greed_historical": {"data": [{"x": 1795564800000, "y": 24.8857}]},
        },
    )

    response = client.get("/fear-greed-index?update_file=false&current=true")
    assert response.status_code == 200
    local_timestamp = datetime.fromisoformat(observed_at).astimezone().replace(tzinfo=None)
    assert response.json() == {
        "value": f"{local_timestamp}, 36.25",
        "file_updated": False,
        "trade_date": trade_date,
        "score": 36.25,
    }


def test_fear_greed_current_does_not_use_history_if_headline_is_missing(client, monkeypatch):
    mock_cnn_response(
        monkeypatch,
        {"fear_and_greed_historical": {"data": [{"x": 1795564800000, "y": 24.8857}]}},
    )

    response = client.get("/fear-greed-index?update_file=false&current=true")
    assert response.status_code == 502
