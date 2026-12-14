"""Fetch and normalize stock news for Market Pulse workflows."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yfinance as yf

from main.data_source.news_inputs import parse_news_file
from main.utils.logger_utils import setup_logging
from main.utils.path_utils import get_resources_path

logger = setup_logging("stock_news")


def _first_present(source: dict[str, Any], keys: list[str]) -> Any:
    for key in keys:
        value = source.get(key)
        if value:
            return value
    return None


def normalize_news_item(item: dict[str, Any]) -> dict[str, Any]:
    # Yahoo may return fields at the top level or inside content.
    content = item.get("content") if isinstance(item.get("content"), dict) else {}
    title = _first_present(item, ["title"]) or _first_present(content, ["title"]) or ""
    publisher = (
        _first_present(item, ["publisher", "provider", "source"])
        or _first_present(content, ["provider", "publisher", "source"])
        or ""
    )
    if isinstance(publisher, dict):
        publisher = _first_present(publisher, ["displayName", "name"]) or ""
    link = ""
    for value in (item.get("link"), item.get("url"), content.get("canonicalUrl"),
                  content.get("clickThroughUrl"), content.get("link"), content.get("url")):
        if isinstance(value, dict):
            value = value.get("url")
        if isinstance(value, str) and value.strip():
            link = value.strip()
            break
    summary = (
        _first_present(item, ["summary", "description"])
        or _first_present(content, ["summary", "description", "previewText"])
        or ""
    )
    publish_time = (
        _first_present(item, ["providerPublishTime", "publishTime", "pubDate"])
        or _first_present(content, ["pubDate", "providerPublishTime", "publishTime"])
    )
    return {
        "title": str(title),
        "publisher": str(publisher),
        "link": str(link),
        "publish_time": publish_time,
        "summary": str(summary),
    }


def get_symbol_news(symbol: str, max_news: int = 5) -> list[dict[str, Any]]:
    normalized_symbol = symbol.strip().upper()
    logger.info("Fetching yfinance news for %s with max_news=%s", normalized_symbol, max_news)
    raw_news = yf.Ticker(normalized_symbol).news or []
    normalized = [
        normalize_news_item(item)
        for item in raw_news[:max_news]
        if isinstance(item, dict)
    ]
    # Drop empty items that provide no useful context to the agent.
    articles = [item for item in normalized if item["title"] or item["summary"]]
    logger.info("Fetched %s usable yfinance news article(s) for %s", len(articles), normalized_symbol)
    return articles


def get_default_news_symbols_from_file() -> list[str]:
    return parse_news_file(Path(get_resources_path("symbols", "news_symbols.txt")).read_bytes())
