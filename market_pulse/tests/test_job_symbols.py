import base64
import time
from concurrent.futures import ThreadPoolExecutor

import jwt
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from main.api import symbol_api
from main.data_source import option_format_conversion as conversion

KEY = b"isolated-symbol-tests-32-byte-key"
PREFIX = "/admin/job-symbols/"
AFTER = PREFIX + "STOCK_AFTER_CLOSE_REFRESH"
OPTIONS = PREFIX + "STOCK_OPTION_DATA_UPDATE"
COMBINE = PREFIX + "COMBINE_EXPIRED_OPTION_PARQUET"
NEWS = PREFIX + "MARKET_NEWS_SUMMARY_RECORD"


def headers(scope="symbols", admin=True):
    now = int(time.time())
    token = jwt.encode(
        dict(
            iss="recorder-backend",
            aud="market-pulse",
            sub="1",
            scope=scope,
            admin=admin,
            iat=now,
            exp=now + 60,
        ),
        KEY,
        algorithm="HS256",
    )
    return {"Authorization": "Bearer " + token}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("MARKET_PULSE_AUTH_SECRET", base64.b64encode(KEY).decode())
    monkeypatch.setattr(symbol_api, "ROOT", tmp_path)
    (tmp_path / "symbols.txt").write_text("^NDX\nDX-Y.NYB\nQQQ")
    (tmp_path / "option_symbols.txt").write_text("AAPL\nSPY\n")
    (tmp_path / "news_symbols.txt").write_text("AMD\n")
    app = FastAPI()
    app.include_router(symbol_api.router)
    with TestClient(app, headers=headers()) as api:
        yield api


def draft(client, url):
    files = client.get(url).json()
    return {
        key: dict(
            version=file["version"],
            original=file["symbols"],
            symbols=file["symbols"].copy(),
            selected=file["symbols"].copy(),
        )
        for key, file in files.items()
    }


def test_scoped_admin_only_and_allowlisted_jobs(client):
    assert client.get(AFTER, headers=headers(admin=False)).status_code == 403
    assert client.put(AFTER, headers=headers("llm"), json={}).status_code == 403
    assert client.get(PREFIX + "UNKNOWN").status_code == 400
    assert set(draft(client, AFTER)) == {"stock", "option"}
    assert set(draft(client, PREFIX + "MARKET_NEWS_SUMMARY_RECORD")) == {"news"}
    assert set(draft(client, PREFIX + "STOCK_DAILY_HISTORY_UPDATE")) == {"stock"}


def test_subsets_do_not_remove_unchecked_symbols(client, tmp_path):
    edits = draft(client, AFTER)
    edits["stock"]["selected"] = []
    edits["option"].update(symbols=["AAPL", "AMD"], selected=["AMD"])
    assert client.put(AFTER, json=edits).status_code == 200
    assert (tmp_path / "symbols.txt").read_text() == "^NDX\nDX-Y.NYB\nQQQ"
    assert draft(client, COMBINE)["option"]["symbols"] == ["AAPL", "AMD"]


def test_save_only_returns_current_versions_for_changed_and_unchanged_lists(client):
    edits = draft(client, AFTER)
    for edit in edits.values():
        edit["selected"] = []
    edits["option"]["symbols"].append("AMD")
    saved = client.put(AFTER, json=edits).json()
    assert saved["saved"]
    latest = draft(client, AFTER)
    assert saved["versions"] == {key: edit["version"] for key, edit in latest.items()}
    assert saved["versions"]["stock"] == edits["stock"]["version"]
    assert saved["versions"]["option"] != edits["option"]["version"]
    assert latest["option"]["symbols"] == ["AAPL", "SPY", "AMD"]
    assert client.put(AFTER, json=edits).status_code == 409


def test_save_only_then_run_with_new_news_types(client, tmp_path):
    edit = draft(client, NEWS)
    rows = ["topic:AMD", "topic:Gold price", "MSFT"]
    edit["news"].update(symbols=rows, selected=[])
    saved = client.put(NEWS, json=edit).json()
    assert (tmp_path / "news_symbols.txt").read_text() == "topic:AMD\ntopic:Gold price\nMSFT\n"
    edit["news"].update(version=saved["versions"]["news"], original=rows, selected=["topic:AMD"])
    assert client.put(NEWS, json=edit).json() == saved


def test_topic_edits_and_selection_round_trip_without_rewriting_legacy_rows(client, tmp_path):
    edit = draft(client, NEWS)
    rows = ["AMD", "topic:gold price", "topic:黄金价格", "topic:सोने की कीमत", "topic:سعر الذهب 2026"]
    edit["news"].update(symbols=rows, selected=[rows[2]])
    assert client.put(NEWS, json=edit).status_code == 200
    assert (tmp_path / "news_symbols.txt").read_text() == "\n".join(rows) + "\n"
    assert client.put(NEWS, json=edit).status_code == 409
    latest = draft(client, NEWS)
    assert latest["news"]["symbols"] == rows
    latest["news"]["symbols"][0] = "topic:AMD"
    latest["news"]["selected"] = ["topic:AMD"]
    assert client.put(NEWS, json=latest).status_code == 200
    assert draft(client, NEWS)["news"]["symbols"][0] == "topic:AMD"


@pytest.mark.parametrize("row", [
    "topic:", "topic:   ", "topic:gold\nprice", "topic:gold\r", "topic:gold\tprice",
    "topic:gold\u2028price", "topic:gold\u200bprice", "topic:gold!", "topic:oil/gas",
    "topic:gold💰", "topic:gold_price", "topic:\u0301", "topic:" + "金" * 301,
    "gold price", "other:AMD",
])
def test_invalid_news_rows_are_rejected_even_when_unchecked(client, tmp_path, row):
    edit = draft(client, NEWS)
    edit["news"]["symbols"].append(row)
    assert client.put(NEWS, json=edit).status_code == 400
    assert (tmp_path / "news_symbols.txt").read_text() == "AMD\n"


def test_topics_are_news_only_and_case_variants_cannot_duplicate(client):
    edit = draft(client, OPTIONS)
    edit["option"]["symbols"].append("topic:Gold")
    assert client.put(OPTIONS, json=edit).status_code == 400
    edit = draft(client, NEWS)
    edit["news"]["symbols"].extend(["topic:Gold", "topic:gold"])
    assert client.put(NEWS, json=edit).status_code == 400


def test_conflict_reports_deltas_and_does_not_write_either_file(client, tmp_path):
    edits = draft(client, AFTER)
    edits["stock"]["symbols"].append("NVDA")
    (tmp_path / "option_symbols.txt").write_text("AAPL\nAMD\n")
    response = client.put(AFTER, json=edits)
    assert response.status_code == 409
    assert "added AMD" in response.json()["detail"] and "removed SPY" in response.json()["detail"]
    assert (tmp_path / "symbols.txt").read_text() == "^NDX\nDX-Y.NYB\nQQQ"
    assert (tmp_path / "option_symbols.txt").read_text() == "AAPL\nAMD\n"


def test_concurrent_admins_across_shared_lists(client):
    a, b = draft(client, COMBINE), draft(client, OPTIONS)
    a["option"]["symbols"].append("AMD")
    b["option"]["symbols"].append("TSLA")
    with ThreadPoolExecutor(2) as pool:
        requests = [
            pool.submit(client.put, url, json=data) for url, data in [(COMBINE, a), (OPTIONS, b)]
        ]
        assert sorted(r.result().status_code for r in requests) == [200, 409]
    assert len(draft(client, OPTIONS)["option"]["symbols"]) == 3


@pytest.mark.parametrize(
    "symbols,selected",
    [
        (["ABC", "ABC"], ["ABC"]),
        (["../X"], ["../X"]),
        (["AMD"], ["SPY"]),
        (["SPY"], ["SPY", "SPY"]),
        (["SPY\nAMD"], ["SPY\nAMD"]),
    ],
)
def test_invalid_drafts_cannot_modify_files(client, symbols, selected):
    edit = draft(client, OPTIONS)
    edit["option"].update(symbols=symbols, selected=selected)
    assert client.put(OPTIONS, json=edit).status_code in (400, 422)
    assert draft(client, OPTIONS)["option"]["symbols"] == ["AAPL", "SPY"]


def test_selected_parquet_run_filters_existing_directories(tmp_path, monkeypatch):
    for symbol in ["SPY", "AMD"]:
        (tmp_path / ("symbol=" + symbol)).mkdir()
    seen = []

    def fake(symbol, *_):
        seen.append(symbol)
        return 1

    monkeypatch.setattr(conversion, "combine_expired_parquet_files_for_symbol", fake)
    monkeypatch.setattr(conversion, "_configure_logging", lambda: None)
    assert conversion.combine_expired_parquet_files(tmp_path, symbols={"AMD"}) == 1
    assert seen == ["AMD"]
    assert conversion.combine_expired_parquet_files(tmp_path) == 2


def test_second_file_write_failure_restores_first_file(client, monkeypatch):
    edits = draft(client, AFTER)
    for edit in edits.values():
        edit["symbols"].append("NVDA")
    replace = symbol_api.replace_file

    def fail_second(path, data):
        if path.name == "option_symbols.txt":
            raise OSError("fixture write failed")
        replace(path, data)

    monkeypatch.setattr(symbol_api, "replace_file", fail_second)
    with pytest.raises(OSError, match="fixture write failed"):
        client.put(AFTER, json=edits)
    for edit in draft(client, AFTER).values():
        assert "NVDA" not in edit["symbols"]


def test_manual_combine_requires_admin_and_keeps_scheduled_default(client, monkeypatch):
    from main.api import option_api

    client.app.include_router(option_api.router)
    calls = []

    def combine(symbols):
        calls.append(symbols)
        return 0

    monkeypatch.setattr(option_api, "combine_expired_parquet_files", combine)
    path = "/options/combine-expired-parquet"
    assert client.post(path, json=["AMD"], headers=headers("llm")).status_code == 403
    assert client.post(path, json=["AMD"]).status_code == 200
    assert client.get(path).status_code == 200
    assert calls == [{"AMD"}, None]
