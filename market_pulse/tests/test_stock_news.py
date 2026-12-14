from main.data_source.stock_news import (
    get_default_news_symbols_from_file,
    get_symbol_news,
    normalize_news_item,
)


def test_normalize_news_item_supports_nested_yfinance_shape():
    result = normalize_news_item({
        "content": {
            "title": "AAPL rises",
            "provider": "Yahoo Finance",
            "canonicalUrl": {"url": "https://example.com"},
            "pubDate": "2026-07-18T10:00:00Z",
            "summary": "Apple news",
        }
    })

    assert result == {
        "title": "AAPL rises",
        "publisher": "Yahoo Finance",
        "link": "https://example.com",
        "publish_time": "2026-07-18T10:00:00Z",
        "summary": "Apple news",
    }


def test_get_symbol_news_normalizes_symbol_and_limits_articles(monkeypatch):
    captured = {}

    class FakeTicker:
        def __init__(self, symbol):
            captured["symbol"] = symbol
            self.news = [
                {"title": "one", "summary": "first"},
                {"title": "two", "summary": "second"},
            ]

    monkeypatch.setattr("main.data_source.stock_news.yf.Ticker", FakeTicker)

    articles = get_symbol_news(" aapl ", 1)

    assert captured["symbol"] == "AAPL"
    assert [article["title"] for article in articles] == ["one"]


def test_nested_yahoo_provider_and_alternative_link():
    result = normalize_news_item({"content": {
        "provider": {"displayName": "Publisher", "url": "https://publisher.test"},
        "canonicalUrl": {"url": None},
        "clickThroughUrl": {"url": "https://news.test/story"},
    }})
    assert result["publisher"] == "Publisher"
    assert result["link"] == "https://news.test/story"


def test_get_default_news_symbols_from_news_symbols_file(monkeypatch, tmp_path):
    captured = {}

    def fake_get_resources_path(*subpaths):
        captured["subpaths"] = subpaths
        return tmp_path / "news_symbols.txt"

    monkeypatch.setattr("main.data_source.stock_news.get_resources_path", fake_get_resources_path)
    (tmp_path / "news_symbols.txt").write_bytes(
        "spy\r\nSPY\r\n\r\ntopic:Gold price\r\ntopic:gold price\r\ntopic:黄金价格".encode()
    )

    assert get_default_news_symbols_from_file() == ["SPY", "topic:Gold price", "topic:黄金价格"]
    assert captured["subpaths"] == ("symbols", "news_symbols.txt")
