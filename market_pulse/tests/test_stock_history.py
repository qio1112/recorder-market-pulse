import json

import pandas as pd

from main.data_source import data_source


def test_daily_history_uses_explicit_full_date_range_and_returns_sorted_rows(monkeypatch):
    captured = {}
    index = pd.to_datetime(["2026-10-06", "2026-10-05"])
    columns = pd.MultiIndex.from_product([
        ["AAPL"],
        ["Open", "High", "Low", "Close", "Volume"],
    ])
    frame = pd.DataFrame(
        [
            [101.0, 103.0, 100.0, 102.0, 1100],
            [99.0, 102.0, 98.0, 101.0, 1000],
        ],
        index=index,
        columns=columns,
    )
    frame.index.name = "Date"

    def fake_download(**kwargs):
        captured.update(kwargs)
        return frame

    monkeypatch.setattr(data_source.yf, "download", fake_download)

    result = json.loads(data_source.get_stock_price_day_history_json(
        ["aapl", "AAPL"],
        end_date="2026-10-09",
    ))

    assert captured["tickers"] == ["AAPL"]
    assert captured["start"] == "1900-01-01"
    assert captured["end"] == "2026-10-09"
    assert captured["interval"] == "1d"
    assert captured["auto_adjust"] is True
    assert captured["repair"] is True
    assert "period" not in captured
    assert result["InvalidSymbols"] == []
    assert result["Data"][0]["Datetime"] == ["2026-10-05", "2026-10-06"]
    assert set(result["Data"][0]) == {"Symbol", "Datetime", "Open", "High", "Low", "Close", "Volume"}
