from datetime import date

from main.api import stock_api


def test_most_recent_trade_date_uses_latest_spx_trade_day(monkeypatch):
    monkeypatch.setattr(
        stock_api,
        "get_most_recent_trade_date_yf",
        lambda: "2026-07-17",
    )

    response = stock_api.most_recent_trade_date()

    assert response.trade_date == date(2026, 7, 17)
