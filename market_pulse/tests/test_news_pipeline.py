import asyncio
import json
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest

from main.data_source.instrument_profile import (
    ProfileResolver,
    from_listing,
    from_metadata,
)
from main.llm.registry import build_registry
from main.llm.runtime.contracts import Turn
from main.llm.schemas import NewsArticle, StockNewsRequest
from main.llm.services.stock_news.config import CONFIG
from main.llm.services.stock_news.retrieval import query_for, select_articles
from main.llm.tools.web_search import SearchUnavailable


@pytest.fixture(autouse=True)
def local_catalog(runtime):
    runtime.providers = [p.model_copy(update={"key": p.name}) for p in runtime.providers]


def searxng_request(**kwargs):
    return StockNewsRequest(
        routing={"primary": "primary", "fallback": "secondary", "searchProvider": "searxng"},
        **kwargs,
    )


def profile(symbol):
    data = {
        "MSFT": ("EQUITY", "Microsoft Corporation", ""),
        "AMD": ("EQUITY", "Advanced Micro Devices, Inc.", ""),
        "QQQ": ("ETF", "Invesco QQQ Trust", "Tracks the NASDAQ-100 Index"),
        "SPY": ("ETF", "SPDR S&P 500 ETF Trust", ""),
        "BOND": ("ETF", "Issuer 20+ Year Treasury Bond ETF", ""),
        "INVERSE": ("ETF", "Inverse 2x Nasdaq-100 ETF", ""),
    }
    if symbol not in data:
        return None
    kind, name, desc = data[symbol]
    return from_metadata(
        symbol,
        dict(
            symbol=symbol,
            quoteType=kind,
            longName=name,
            longBusinessSummary=desc,
            industry="Semiconductors" if symbol == "AMD" else "",
        ),
    )


@pytest.mark.parametrize(
    "symbol,expected",
    [
        ("MSFT", "Microsoft Corporation business"),
        ("AMD", "Advanced Micro Devices, Inc. Semiconductors"),
        ("SPY", "S&P 500"),
        ("QQQ", "NASDAQ-100"),
        ("BOND", "20+ Year Treasury"),
        ("INVERSE", "Inverse 2x Nasdaq-100"),
    ],
)
def test_query_uses_verified_subject(symbol, expected):
    assert expected in query_for(profile(symbol))


def test_ambiguous_or_incomplete_profiles():
    assert from_metadata("QQQ", dict(symbol="QQQ", quoteType="ETF", longName="Unspecified fund")) is None
    assert (
        from_metadata(
            "QQQ",
            dict(symbol="QQQ", quoteType="ETF", longName="Unspecified fund"),
            ("Apple", "Microsoft"),
        ).exposure
        == "Apple Microsoft"
    )
    assert from_metadata("AMD", dict(symbol="OTHER", quoteType="EQUITY", longName="Other")) is None
    listing = NewsArticle(
        title="Microsoft Corporation Common Stock (MSFT)",
        link="https://www.nasdaq.com/market-activity/stocks/msft",
    )
    assert from_listing("MSFT", [listing]).name == "Microsoft Corporation"
    assert from_listing("OTHER", [listing]) is None
    assert (
        from_listing("MSFT", [listing.model_copy(update={"link": "https://example.com/MSFT"})]) is None
    )


def test_filter_dates_relevance_and_duplicates():
    good = NewsArticle(
        title="Microsoft releases a new product",
        link="https://sample.test/foo",
        publish_time="2026-04-01",
    )
    articles = [
        good.model_copy(update={"publish_time": "2024-01-01"}),
        good.model_copy(update={"title": "MSFT unrelated ticker collision"}),
        good,
        good.model_copy(update={"link": good.link + "?utm_source=x", "title": "Other Microsoft news"}),
        good.model_copy(update={"link": "https://other.test", "title": good.title + "!"}),
    ]
    assert select_articles(
        profile("MSFT"), articles, datetime(2026, 4, 1, tzinfo=timezone.utc), 5, CONFIG
    ) == [good]


def test_msft_question_with_a_current_development_survives_background_filter():
    news = NewsArticle(
        title="What is neuralese? Why Microsoft is worried about how AI agents communicate",
        link="https://sample.test/current", publish_time="2026-04-01",
    )
    background = news.model_copy(update={"title": "What is Microsoft?", "link": "https://sample.test/info"})
    assert select_articles(
        profile("MSFT"), [background, news], datetime(2026, 4, 1, tzinfo=timezone.utc), 5, CONFIG
    ) == [news]


class Search:
    def __init__(self):
        self.queries = []
        self.active = self.peak = 0

    async def search(self, query, *, news=False, limit=10, news_range="day"):
        self.queries.append((query, news))
        self.active += 1
        self.peak = max(self.peak, self.active)
        await asyncio.sleep(0.01)
        self.active -= 1
        if not news or "Treasury" in query:
            return []
        return [
            NewsArticle(
                title=query + " rises after earnings",
                link="https://source.test/story",
                publish_time="just now",
            )
        ]


def test_mixed_topics_skip_resolution_and_ticker_feeds(runtime, monkeypatch, caplog):
    caplog.set_level("INFO", logger="uvicorn.error")
    resolver = AsyncMock()
    resolver.resolve.return_value = profile("MSFT")
    yahoo_calls = []
    monkeypatch.setattr("main.llm.services.stock_news.feeds.get_symbol_news",
                        lambda symbol, **kwargs: yahoo_calls.append(symbol) or [])
    web = Search()
    runtime.client.script.extend([Turn('{"stories":[{"article_id":1,"summary":"A dated result."}]}')] * 3)
    registry = build_registry(runtime=runtime, web=web, resolver=resolver)
    request = searxng_request(symbols=["topic:Gold price", "msft", "topic:黄金价格", "topic:gold price"])
    result = asyncio.run(registry.run("stock_news", request))
    resolver.resolve.assert_awaited_once_with("MSFT")
    assert yahoo_calls == ["MSFT"]
    assert [s.symbol for s in result.summaries] == ["topic:Gold price", "MSFT", "topic:黄金价格"]
    assert [s.searched_with for s in result.summaries] == [
        ["SearXNG"], ["SearXNG", "Yahoo Finance"], ["SearXNG"],
    ]
    for phrase in ("Gold price", "黄金价格"):
        assert web.queries.count((phrase, True)) == 2
        assert phrase not in caplog.text
    assert all("topic:" not in query for query, _ in web.queries)
    payloads = [json.loads(call["messages"][1]["content"]) for call in runtime.client.calls]
    topics = [p for p in payloads if p["kind"] == "TOPIC"]
    assert {p["topic"] for p in topics} == {"Gold price", "黄金价格"}
    assert all("symbol" not in p and "instrument" not in p for p in topics)


def test_scheduled_topic_uses_five_distinct_dated_stories_and_enrichment(runtime, monkeypatch):
    from main.llm.tools.url_reader import ReadPage

    monkeypatch.setattr("main.llm.services.stock_news.service.get_default_news_symbols_from_file",
                        lambda: ["topic:gold price"])
    titles = ["Bullion banks raise estimates", "Gold price falls in London", "Indian gold buyers pause",
              "Central bank buys gold", "Futures climb on rate news", "Miners forecast more demand"]
    articles = [NewsArticle(title=title, publish_time="just now", link=f"https://example.org/{i}",
                            summary="Gold news") for i, title in enumerate(titles)]
    stale = articles[0].model_copy(update={"publish_time": "2020-01-01", "title": "Older gold story"})
    web, reader, resolver = AsyncMock(), AsyncMock(), AsyncMock()
    web.search.return_value = [stale, articles[0], *articles]
    reader.read.return_value = ReadPage(status="ok", media_type="text/html", final_host="example.org",
                                       text="Bullion banks raise estimates for gold this year.", truncated=False)
    runtime.client.script.append(Turn(json.dumps({"stories": [
        {"article_id": i, "summary": f"Gold development {i}."} for i in range(1, 6)
    ]})))
    registry = build_registry(runtime=runtime, web=web, reader=reader, resolver=resolver)
    result = asyncio.run(registry.run("stock_news", searxng_request()))
    resolver.resolve.assert_not_awaited()
    web.search.assert_awaited_once_with("gold price", news=True, limit=20, news_range="week")
    assert reader.read.await_count == 5
    payload = json.loads(runtime.client.calls[0]["messages"][1]["content"])
    assert payload["results"][0]["summary"] == reader.read.return_value.text
    assert payload["results"][1]["summary"] == "Gold news"
    subject, = result.summaries
    assert subject.article_count == 5
    assert [a.link for a in subject.articles] == [a.link for a in articles[:5]]
    assert all(a.search_sources == ["SearXNG"] for a in subject.articles)


def test_topic_no_news_and_failed_search_are_distinct(runtime):
    web = AsyncMock()
    web.search.return_value = []
    registry = build_registry(runtime=runtime, web=web)
    request = searxng_request(symbols=["topic:سعر الذهب"])
    subject, = asyncio.run(registry.run("stock_news", request)).summaries
    assert subject.article_count == 0 and "No verified news" in subject.summary
    assert subject.searched_with == ["SearXNG"] and not subject.unavailable_searches
    web.search.side_effect = SearchUnavailable("offline")
    with pytest.raises(SearchUnavailable):
        asyncio.run(registry.run("stock_news", request))
    assert not runtime.client.calls


def test_mixed_batch_preserves_order_and_evidence(runtime):
    search = Search()
    registry = build_registry(
        runtime=runtime, web=search, resolver=ProfileResolver(search, fetch=profile)
    )
    runtime.client.script.extend(
        [Turn('{"stories":[{"article_id":9,"summary":"invalid"}]}')]
        + [
            Turn(
                '{"stories":[{"article_id":1,"summary":"Source summary."},{"article_id":1,"summary":"Source summary."}]}'
            )
        ]
        * 4
    )
    request = searxng_request(
        symbols=["MSFT", "spy", "AMD", "QQQ", "SPY", "BOND", "UNKNOWN"], max_workers=2
    )
    response = asyncio.run(registry.run("stock_news", request))
    assert [s.symbol for s in response.summaries] == ["MSFT", "SPY", "AMD", "QQQ", "BOND", "UNKNOWN"]
    assert response.summaries[0].articles[0].link == "https://source.test/story"
    assert [s.article_count for s in response.summaries] == [1, 1, 1, 1, 0, 0]
    assert response.summaries[-2].instrument_resolved
    assert not response.summaries[-1].instrument_resolved
    assert "Insufficient" in response.summaries[-1].summary
    assert search.peak <= 2 and len(search.queries) == 11
    assert all(q != "UNKNOWN" and (news or "site:nasdaq.com" in q) for q, news in search.queries)
    assert len(runtime.client.calls) == 5 and not any(c["tools"] for c in runtime.client.calls)


def test_metadata_throttling_does_not_fail_a_whole_group(runtime):
    from yfinance.exceptions import YFRateLimitError

    def throttled(symbol):
        raise YFRateLimitError()

    search = Search()
    registry = build_registry(
        runtime=runtime, web=search, resolver=ProfileResolver(search, fetch=throttled)
    )
    result = asyncio.run(registry.run("stock_news", searxng_request(symbols=["MSFT", "AMD", "SPY"])))
    assert len(result.summaries) == 3
    assert all(item.rate_limited and not item.instrument_resolved for item in result.summaries)
    assert not runtime.client.calls


def test_all_unresolved_and_mcp_failure_are_errors(runtime):
    search = Search()
    registry = build_registry(
        runtime=runtime, web=search, resolver=ProfileResolver(search, fetch=profile)
    )
    with pytest.raises(RuntimeError, match="verified"):
        asyncio.run(registry.run("stock_news", searxng_request(symbols=["UNKNOWN"])))

    async def fail(*args, **kwargs):
        raise SearchUnavailable("offline")

    search.search = fail
    with pytest.raises(SearchUnavailable):
        asyncio.run(registry.run("stock_news", searxng_request(symbols=["AMD"])))
    assert not runtime.client.calls


def test_cache_coalesces_and_expires_etf_metadata():
    calls = []

    def fetch(symbol):
        calls.append(symbol)
        return profile(symbol)

    async def run():
        resolver = ProfileResolver(Search(), fetch=fetch, etf_ttl=0)
        await asyncio.gather(resolver.resolve("MSFT"), resolver.resolve("MSFT"))
        await resolver.resolve("SPY")
        await resolver.resolve("SPY")

    asyncio.run(run())
    assert calls == ["MSFT", "SPY", "SPY"]


def test_matching_amazon_and_index_variants():
    settings = CONFIG
    now = datetime.now(timezone.utc)
    amazon = from_metadata("AMZN", dict(symbol="AMZN", quoteType="EQUITY", longName="Amazon.com, Inc."))
    for item, title in [(amazon, "Amazon quarterly results"), (profile("SPY"), "S&P500 stocks")]:
        article = NewsArticle(title=title, link="https://example.test/", publish_time=now.isoformat())
        assert select_articles(item, [article], now, 5, settings) == [article]


@pytest.mark.parametrize(
    "symbol,company,headline,match",
    [
        ("WIX", "Wix.com Ltd.", "Wix.com Ltd. announces quarterly results", True),
        ("WIX", "Wix.com Ltd.", "Wix.com increases guidance", True),
        ("WIX", "Wix.com Ltd.", "WIX unrelated ticker collision", False),
        ("ABC", "ABC Corporation", "ABC Corporation raises guidance", True),
        ("ABC", "ABC Corporation", "ABC reports unrelated news", False),
    ],
)
def test_verified_company_name_that_shortens_to_ticker(symbol, company, headline, match):
    now = datetime.now(timezone.utc)
    issuer = from_metadata(
        symbol, dict(symbol=symbol, quoteType="EQUITY", longName=company, shortName=symbol)
    )
    article = NewsArticle(title=headline, link="https://example.test/", publish_time=now.isoformat())
    assert select_articles(issuer, [article], now, 5, CONFIG) == ([article] if match else [])


def test_repeated_retrieval_shared_across_two_etfs(runtime):
    class SameIndex:
        async def resolve(self, symbol):
            from dataclasses import replace

            return replace(profile("SPY"), symbol=symbol)

    search = Search()
    registry = build_registry(runtime=runtime, web=search, resolver=SameIndex())
    runtime.client.script.extend([Turn('{"stories":[{"article_id":1,"summary":"Stocks moved."}]}')] * 2)
    result = asyncio.run(registry.run("stock_news", searxng_request(symbols=["SPY", "VOO"])))
    assert [s.symbol for s in result.summaries] == ["SPY", "VOO"]
    assert search.queries == [("S&P 500", True), ("S&P 500 market news", True)]


def test_news_generation_limit_is_independent_from_search(runtime, monkeypatch):
    from main.llm.services.stock_news import StockNewsService
    from main.llm.services.stock_news.config import worker_limit

    monkeypatch.setenv("STOCK_NEWS_MAX_CONCURRENT_GENERATIONS", "100")
    assert worker_limit("STOCK_NEWS_MAX_CONCURRENT_GENERATIONS", 1) == 4
    monkeypatch.setattr(
        StockNewsService, "config", CONFIG.model_copy(update={"workers": 4, "generations": 1})
    )
    search = Search()
    registry = build_registry(
        runtime=runtime, web=search, resolver=ProfileResolver(search, fetch=profile)
    )
    active = 0
    calls = 0

    async def generate(*args):
        nonlocal active, calls
        assert active == 0
        active += 1
        calls += 1
        await asyncio.sleep(0.01)
        active -= 1
        return Turn('{"stories":[{"article_id":1,"summary":"Source summary."}]}')

    runtime.client.complete = generate
    asyncio.run(registry.run("stock_news", searxng_request(symbols=["AMD", "MSFT", "QQQ", "SPY"])))
    assert calls == 4
    assert search.peak > 1


@pytest.mark.parametrize(
    "stamp,keep",
    [
        ("2026-12-12T05:00:00Z", True),
        ("2026-12-12T04:59:59Z", False),
        ("2026-12-13T00:30:00Z", True),
        ("2026-12-13T02:30:00Z", False),
        ("2026-12-12", True),
        ("2026-12-11", False),
        ("18 hours ago", True),
        ("22 hours ago", False),
        ("50 minutes ago", True),
        (None, False),
        ("undated", False),
    ],
)
def test_local_reporting_day_boundaries(stamp, keep):
    from zoneinfo import ZoneInfo

    now = datetime(2026, 12, 12, 20, tzinfo=ZoneInfo("America/New_York"))
    article = NewsArticle(
        title="Microsoft announced a new release", publish_time=stamp, link="https://news.test/a"
    )
    result = select_articles(profile("MSFT"), [article], now, 5, CONFIG)
    assert bool(result) == keep
    if keep and str(stamp).endswith("ago"):
        assert datetime.fromisoformat(result[0].publish_time).date() == now.date()


@pytest.mark.parametrize(
    "summary,ids",
    [
        ("Microsoft is a multinational technology company.", [1]),
        ("Microsoft specializes in software and cloud services.", [1]),
        ("", []),
        ("Microsoft sells software.", []),
    ],
)
def test_model_cannot_fill_a_daily_brief_with_background(runtime, summary, ids):
    import json

    search = Search()
    registry = build_registry(
        runtime=runtime, web=search, resolver=ProfileResolver(search, fetch=profile)
    )
    runtime.client.script.append(
        Turn(json.dumps(dict(stories=[dict(summary=summary, article_id=i) for i in ids])))
    )
    result = asyncio.run(registry.run("stock_news", searxng_request(symbols=["MSFT"])))
    item = result.summaries[0]
    assert item.summary.startswith("No verified news for ")
    assert item.articles == [] and item.article_count == 0


def test_dated_second_pass_precedes_undated_searxng_hit(runtime):
    import json

    from main.llm.runtime.contracts import Context
    from main.llm.services.stock_news import StockNewsService

    class Feed:
        def __init__(self):
            self.calls = []

        async def search(self, query, *, news, news_range, limit):
            self.calls.append((query, news_range))
            if news_range == "week":
                return [
                    NewsArticle(title="Microsoft company profile", publish_time="10 minutes ago"),
                    NewsArticle(title="Microsoft announced dividends", link="https://example.test/dividends"),
                ]
            return [
                NewsArticle(title="Microsoft issued bonds", publish_time="1 day ago", link="https://example.test/old"),
                NewsArticle(
                    title="Microsoft released a patch",
                    link="https://example.test/patch",
                    publish_time="2 hours ago",
                ),
            ]

    feed = Feed()
    service = StockNewsService(runtime, feed, ProfileResolver(feed, fetch=profile))
    context = Context(now=datetime.fromisoformat("2026-12-13T01:00:00+00:00"))
    runtime.client.script.append(
        Turn('{"stories":[{"article_id":1,"summary":"Microsoft released a patch."}]}')
    )
    response = asyncio.run(service.run(searxng_request(symbols=["MSFT"], max_news_per_symbol=1), context))
    assert feed.calls == [("Microsoft", "week"), ("Microsoft news", None)]
    payload = json.loads(runtime.client.calls[0]["messages"][1]["content"])
    assert payload["today"] == "2026-12-12"
    assert [r["title"] for r in payload["results"]] == ["Microsoft released a patch"]
    assert response.summaries[0].articles[0].link == "https://example.test/patch"


def test_symbol_prefers_yahoo_then_dated_and_undated_web_results(runtime, monkeypatch):
    from main.llm.runtime.contracts import Context

    base = "https://example.test/"
    monkeypatch.setattr("main.llm.services.stock_news.feeds.get_symbol_news", lambda *args, **kwargs: [
        dict(title="Microsoft increases dividends", link=base + "income", publish_time="4 hours ago"),
        dict(title="Microsoft acquires a studio", link=base + "studio", publish_time="5 hours ago"),
        dict(title="Microsoft reports earnings", link=base + "missing"),
    ])
    web = AsyncMock()
    web.search.return_value = [
        NewsArticle(title="Microsoft launches a new console", link=base + "console"),
        NewsArticle(title="Microsoft increases dividends", link=base + "income?utm_source=x", publish_time="just now"),
        NewsArticle(title="Microsoft issues bonds", link=base + "bonds", publish_time="1 minute ago"),
        NewsArticle(title="Microsoft opens another office", link=base + "office"),
    ]
    service = build_registry(
        runtime=runtime, web=web, resolver=ProfileResolver(web, fetch=profile)
    ).services["stock_news"]
    context = Context(now=datetime.fromisoformat("2026-12-14T16:00:00-05:00"))
    runtime.client.script.append(Turn(json.dumps({"stories": [
        {"article_id": i, "summary": f"Development {i}."} for i in (4, 3, 1, 2)
    ]})))
    request = searxng_request(symbols=["MSFT"], max_news_per_symbol=4)
    result = asyncio.run(service.run(request, context))
    articles = result.summaries[0].articles
    assert [a.link for a in articles] == [base + key for key in ("income", "studio", "bonds", "console")]
    assert articles[0].search_sources == ["SearXNG", "Yahoo Finance"]
    assert articles[0].publish_time == "2026-12-14T12:00:00-05:00"
    assert articles[-1].publish_time is None
    evidence = json.loads(runtime.client.calls[0]["messages"][1]["content"])["results"]
    assert [row["title"] for row in evidence] == [a.title for a in articles]
    assert evidence[-1]["publish_time"] is None


def test_topic_missing_dates_respect_known_dates_and_historical_retries(runtime):
    from main.llm.runtime.contracts import Context

    base = "https://example.test/"
    missing = NewsArticle(title="Oil prices rebound", link=base + "rebound")
    stale = NewsArticle(title="Refinery demand falls", link=base + "demand")
    old = stale.model_copy(update={"link": stale.link + "?utm_source=a", "publish_time": "2 days ago"})
    future = NewsArticle(title="Oil fields reopen", link=base + "future", publish_time="2026-12-15")
    older = NewsArticle(title="Pipeline suspended", link=base + "pipeline", publish_time="3 weeks ago")
    web = AsyncMock()
    web.search.side_effect = [[missing, stale], [missing, old, future, older]] * 2
    service = build_registry(runtime=runtime, web=web).services["stock_news"]
    context = Context(now=datetime.fromisoformat("2026-12-14T16:00:00-05:00"))
    request = searxng_request(symbols=["topic:Crude Oil"])
    runtime.client.script.append(Turn('{"stories":[{"article_id":1,"summary":"Oil prices rebounded."}]}'))
    result = asyncio.run(service.run(request, context))
    article, = result.summaries[0].articles
    assert article.link == missing.link and article.publish_time is None
    prompt, payload = runtime.client.calls[0]["messages"]
    assert "publish_time is null" in prompt["content"]
    row, = json.loads(payload["content"])["results"]
    assert row["title"] == missing.title and row["publish_time"] is None
    retry = searxng_request(symbols=request.symbols, reporting_date="2026-12-13")
    assert not asyncio.run(service.run(retry, context)).summaries[0].articles
    assert len(runtime.client.calls) == 1


def test_combined_search_keeps_yahoo_slots_and_prefers_dated_supplements_to_undated_hits():
    from main.llm.schemas import SummarizedArticle
    from main.llm.services.stock_news.retrieval import merge_stories

    def story(key, source, stamp="2026-12-14"):
        return SummarizedArticle(title=key, link="https://example.test/" + key, news_summary=key,
                                 publish_time=stamp, search_sources=[source])

    first = story("Dividend", "Yahoo Finance")
    second = story("Bonds", "Yahoo Finance")
    undated = story("Acquisition", "SearXNG", None)
    extra = story("Plant", "OpenAI Web Search")
    assert merge_stories([first, second, undated], [extra], 2, CONFIG) == [first, second]
    assert merge_stories([first, second, undated], [extra], 3, CONFIG) == [first, second, extra]


def test_reader_dates_undated_hits_without_losing_links_or_fallback_snippets(runtime):
    from main.llm.runtime.contracts import Context
    from main.llm.tools.url_reader import ReadPage

    web, reader = AsyncMock(), AsyncMock()
    web.search.return_value = [
        NewsArticle(title=title, link="https://example.test/" + key, summary="Gold update")
        for key, title in [("old", "Gold demand falls"), ("now", "Gold futures rise"), ("unknown", "Gold exports jump")]
    ]

    async def read(url):
        if url.endswith("unknown"):
            raise TimeoutError
        current = url.endswith("now")
        return ReadPage(status="ok", final_host="example.test", media_type="text/html", truncated=False,
                        text="Gold futures rise on new figures." if current else "Gold demand falls sharply.",
                        published_at="2026-12-14" if current else "2026-12-13")

    reader.read.side_effect = read
    service = build_registry(runtime=runtime, web=web, reader=reader).services["stock_news"]
    context = Context(now=datetime.fromisoformat("2026-12-14T16:00:00-05:00"))
    runtime.client.script.append(Turn('{"stories":[{"article_id":1,"summary":"Futures rose."},'
                                      '{"article_id":2,"summary":"Exports jumped."}]}'))
    result = asyncio.run(service.run(searxng_request(symbols=["topic:Gold Price"]), context))
    dated, missing = result.summaries[0].articles
    assert dated.link.endswith("/now") and dated.publish_time == "2026-12-14"
    assert missing.link.endswith("/unknown") and missing.publish_time is None
    rows = json.loads(runtime.client.calls[0]["messages"][1]["content"])["results"]
    assert [row["summary"] for row in rows] == ["Gold futures rise on new figures.", "Gold update"]


def test_numeric_source_markers_stay_out_of_the_paragraph():
    from main.llm.services.stock_news.service import clean_summary

    assert clean_summary("Earnings rose 5%. (2, 3) Shares gained $2.50. [2]") == (
        "Earnings rose 5%. Shares gained $2.50."
    )
    assert clean_summary("Shares closed at $2.50") == "Shares closed at $2.50"
    assert clean_summary("Shares gained 2%. 3") == "Shares gained 2%."
    assert (
        clean_summary("Revenue reached $2.5 billion in 2026.") == "Revenue reached $2.5 billion in 2026."
    )


def test_story_ids_pair_paragraphs_with_their_own_sources_across_midnight(runtime):
    import json

    from main.llm.runtime.contracts import Context
    from main.llm.services.stock_news import StockNewsService

    class Feed:
        async def search(self, query, **kwargs):
            return [
                NewsArticle(
                    title="Microsoft " + title,
                    summary="Original snippet",
                    link="https://example.test/" + str(i),
                    publish_time="30 minutes ago",
                )
                for i, title in enumerate(
                    ["issued bonds", "released a patch", "earlier session recap"], 1
                )
            ]

    feed = Feed()
    service = StockNewsService(runtime, feed, ProfileResolver(feed, fetch=profile))
    context = Context(now=datetime.fromisoformat("2026-12-13T05:10:00+00:00"))
    runtime.client.script.append(
        Turn(
            json.dumps(
                {
                    "stories": [
                        {"article_id": 2, "summary": "Patch released.\nIt fixes a bug. [2]"},
                        {"article_id": 3, "summary": "Microsoft fell 2.9% on Thursday, Dec. 10."},
                        {"article_id": 1, "summary": "Bonds issued."},
                        {"article_id": 2, "summary": "Duplicate."},
                    ]
                }
            )
        )
    )
    result = asyncio.run(
        service.run(searxng_request(symbols=["MSFT"], reporting_date="2026-12-12"), context)
    )
    item = result.summaries[0]
    assert len(runtime.client.calls) == 1
    assert "https://" not in runtime.client.calls[0]["messages"][1]["content"]
    assert item.summary == "Patch released. It fixes a bug.\n\nBonds issued."
    assert [(a.news_summary, a.link, a.summary) for a in item.articles] == [
        ("Patch released. It fixes a bug.", "https://example.test/2", "Original snippet"),
        ("Bonds issued.", "https://example.test/1", "Original snippet"),
    ]


def test_concurrent_groups_share_worker_and_inference_limits(runtime, monkeypatch):
    from main.llm.services.stock_news import StockNewsService

    monkeypatch.setattr(
        StockNewsService, "config", CONFIG.model_copy(update={"workers": 3, "generations": 2})
    )
    search = Search()
    registry = build_registry(
        runtime=runtime, web=search, resolver=ProfileResolver(search, fetch=profile)
    )
    active = peak = 0

    async def generate(provider, *args):
        nonlocal active, peak
        active += 1
        peak = max(active, peak)
        await asyncio.sleep(0.02)
        active -= 1
        assert provider.timeout_seconds == 300
        return Turn('{"stories":[{"article_id":1,"summary":"Prices rose."}]}')

    runtime.providers[0] = runtime.providers[0].model_copy(update={"resolve_local_model": True})
    runtime.client.complete = generate

    async def run():
        return await asyncio.gather(
            *(
                registry.run("stock_news", searxng_request(symbols=group))
                for group in [["MSFT", "AMD"], ["SPY", "QQQ"]]
            )
        )

    groups = asyncio.run(run())
    assert [len(group.summaries) for group in groups] == [2, 2]
    assert peak == 2
    assert 1 < search.peak <= 3
    assert runtime.providers[0].timeout_seconds == 1


@pytest.mark.parametrize("reader_outcome", ["ok", "offline", "stale", "mismatch", "budget"])
def test_news_enriches_selected_searxng_hits_only_and_keeps_api_snippets(
    runtime, monkeypatch, reader_outcome
):
    import json
    from unittest.mock import AsyncMock

    from main.llm.runtime.contracts import Context
    from main.llm.tools.url_reader import ReadPage

    search = Search()
    original = NewsArticle(
        title="Microsoft increases dividend", link="https://source.test/dividend?utm_source=search",
        publish_time="1 hour ago", summary="Original snippet", engines=["Bing News"],
    )
    search.search = AsyncMock(return_value=[
        original,
        NewsArticle(
            title="Microsoft released a patch", link="https://source.test/past",
            publish_time="2025-04-01", summary="Stale snippet",
        ),
    ])
    monkeypatch.setattr(
        "main.llm.services.stock_news.feeds.get_symbol_news",
        lambda *args, **kwargs: [
            dict(
                title=original.title, link="https://source.test/dividend",
                publish_time="15 minutes ago", summary="Yahoo duplicate",
            ),
            dict(
                title="Microsoft issued bonds", link="https://source.test/bonds",
                publish_time="30 minutes ago", summary="Yahoo only",
            ),
        ],
    )
    reader = AsyncMock()
    excerpt = "Microsoft increases its quarterly dividend to 19 cents per share."
    reader.read.return_value = ReadPage(
        status="ok", text=excerpt, media_type="text/html",
        final_host="other.test" if reader_outcome == "mismatch" else "source.test",
        published_at="2024-04-01" if reader_outcome == "stale" else "2026-04-01",
        truncated=False,
    )
    if reader_outcome == "offline":
        reader.read.side_effect = TimeoutError
    service = build_registry(
        runtime=runtime, web=search, reader=reader, resolver=ProfileResolver(search, fetch=profile)
    ).services["stock_news"]
    if reader_outcome == "budget":
        service.config = service.config.model_copy(update={"token_budget": 3500})
    runtime.client.script.append(Turn('{"stories":[{"article_id":1,"summary":"Dividend increased."}]}'))
    context = Context(now=datetime.fromisoformat("2026-04-01T14:00:00-04:00"))
    result = asyncio.run(service.run(searxng_request(symbols=["MSFT"]), context))
    reader.read.assert_awaited_once_with(original.link)
    assert len(runtime.client.calls) == 1 and not runtime.client.calls[0]["tools"]
    payload = json.loads(runtime.client.calls[0]["messages"][1]["content"])
    assert ("page excerpts" in runtime.client.calls[0]["messages"][0]["content"]) == (reader_outcome == "ok")
    assert [row["summary"] for row in payload["results"]] == [
        excerpt if reader_outcome == "ok" else "Yahoo duplicate", "Yahoo only",
    ]
    item = result.summaries[0]
    saved = item.articles[0]
    assert saved.summary == "Yahoo duplicate" and original.summary == "Original snippet"
    assert saved.link == "https://source.test/dividend"
    assert saved.search_sources == ["SearXNG (Bing News)", "Yahoo Finance"]
    assert not item.unavailable_searches and not item.rate_limited
    assert excerpt not in result.model_dump_json()
