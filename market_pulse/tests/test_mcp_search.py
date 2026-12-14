import asyncio
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import anyio
import httpx
import pytest
from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult, TextContent

from main.data_source.news_inputs import Topic
from main.llm.services.stock_news.config import CONFIG
from main.llm.services.stock_news.feeds import searxng_news
from main.llm.tools.web_search import (
    SearchDegraded,
    SearchUnavailable,
    SearxngMcpSearch,
    articles_from_result,
)
from main.utils.rate_limit import is_rate_limited


def test_authenticated_native_mcp_and_concurrent_queries(monkeypatch):
    server = FastMCP("test", stateless_http=True, json_response=True)
    calls = []

    @server.tool()
    def searxng_web_search(
        query: str,
        categories: str = "",
        time_range: str = "",
        response_format: str = "",
        num_results: int = 0,
    ) -> dict:
        calls.append((query, categories, time_range, response_format, num_results))
        return {"results": [{"title": "Apple", "url": "https://source.test", "content": "Update"}]}

    @server.tool()
    def unrelated():
        raise AssertionError("Unexpected tool")

    app = server.streamable_http_app()
    real_client = httpx.AsyncClient
    headers = []

    def client(**kwargs):
        headers.append(kwargs["headers"])
        return real_client(transport=httpx.ASGITransport(app=app), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", client)

    async def run():
        search = SearxngMcpSearch("http://localhost:3000/mcp", "sample")
        async with server.session_manager.run():
            first, second, third = await asyncio.gather(
                search.search("Apple", news=True), search.search("Other"),
                search.search("Broad", news=True, news_range=None),
            )
            assert first == second == third
            assert first[0].publisher == "source.test"
            assert search._properties["query"]["type"] == "string"

    asyncio.run(run())
    assert headers == [{"Authorization": "Bearer sample"}] * 3
    assert sorted(calls) == [
        ("Apple", "news", "day", "json", 10),
        ("Broad", "news", "", "json", 10),
        ("Other", "", "", "json", 10),
    ]


def test_mcp_search_requires_auth_token():
    with pytest.raises(SearchUnavailable, match="TOKEN"):
        asyncio.run(SearxngMcpSearch(auth_token="").search("sample"))


def test_degraded_tool_response_survives_session_cleanup(monkeypatch):
    server = FastMCP("test", stateless_http=True, json_response=False)

    @server.tool()
    def searxng_web_search(query: str) -> CallToolResult:
        return CallToolResult(
            isError=True,
            content=[
                TextContent(
                    type="text",
                    text=(
                        f'🔍 Search Degraded: No results for "{query}", and these engines failed: '
                        "bing news (parsing error), reuters (Suspended: HTTP error)."
                    ),
                )
            ],
        )

    app = server.streamable_http_app()
    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: real_client(transport=httpx.ASGITransport(app=app), **kw)
    )

    async def run():
        async with server.session_manager.run():
            search = SearxngMcpSearch("http://localhost:3000/mcp", "sample")
            with pytest.raises(SearchDegraded) as exc:
                await search.search("NASDAQ-100 market news", news=True)
            assert "NASDAQ" not in str(exc.value)

    asyncio.run(run())


def test_parse_json_text_empty_and_tool_failure():
    def parse(text, error=False):
        return articles_from_result(
            SimpleNamespace(
                isError=error, structuredContent=None, content=[SimpleNamespace(type="text", text=text)]
            ),
            10,
        )

    assert parse('{"results":[]}') == []
    assert parse("Title: One\nDescription: Test\nURL: https://example.com")[0].title == "One"
    with pytest.raises(SearchUnavailable):
        parse("Error")
    with pytest.raises(SearchUnavailable):
        parse("No results found", True)


@pytest.mark.parametrize("message", [
    "HTTP 429: Too many requests",
    "Search Degraded: No results for private query, and these engines failed: google (rate limited)",
])
def test_mcp_rate_limits_are_recognizable_without_echoing_the_tool_error(message):
    result = CallToolResult(isError=True, content=[TextContent(type="text", text=message)])
    with pytest.raises(SearchUnavailable) as failure:
        articles_from_result(result, 5)
    assert is_rate_limited(failure.value)
    assert message not in str(failure.value)


def test_mcp_transport_429_survives_exception_wrapping(monkeypatch):
    real_client = httpx.AsyncClient
    transport = httpx.MockTransport(lambda request: httpx.Response(429, json={"error": "throttled"}))
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real_client(transport=transport, **kw))
    search = SearxngMcpSearch("http://localhost:3000/mcp", "sample")
    with pytest.raises(SearchUnavailable) as failure:
        asyncio.run(search.search("market news", news=True))
    assert is_rate_limited(failure.value)


def test_mcp_discovery_restarts_after_timeout(monkeypatch):
    from contextlib import asynccontextmanager

    from main.llm.tools import web_search

    calls = []

    @asynccontextmanager
    async def transport(*args, **kwargs):
        if not calls:
            calls.append("timeout")
            raise TimeoutError
        writer, read = anyio.create_memory_object_stream(1)
        write, receiver = anyio.create_memory_object_stream(1)
        async with writer, receiver:
            yield read, write, None
            # A notification emitted during DELETE must still have a live receiver.
            await writer.send("closing")

    class Session:
        def __init__(self, read, write):
            self.read, self.write = read, write

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            await self.read.aclose()
            await self.write.aclose()

        async def list_tools(self):
            calls.append("discovery")
            return SimpleNamespace(
                tools=[
                    SimpleNamespace(name="searxng_web_search", inputSchema={"properties": {"query": {}}})
                ]
            )

        async def initialize(self):
            pass

        async def call_tool(self, name, args):
            assert args == {"query": "test"}
            return SimpleNamespace(isError=False, structuredContent={"results": []})

    monkeypatch.setattr(web_search, "streamable_http_client", transport)
    monkeypatch.setattr(web_search, "ClientSession", Session)
    search = SearxngMcpSearch(auth_token="fixture")
    with pytest.raises(SearchUnavailable):
        asyncio.run(search.search("test"))
    assert asyncio.run(search.search("test")) == []
    assert calls == ["timeout", "discovery"]


def test_bing_news_metadata_supplies_publication_age_and_publisher():
    result = SimpleNamespace(
        isError=False,
        structuredContent={
            "results": [
                {
                    "title": "News",
                    "url": "https://example.test/news",
                    "publishedDate": None,
                    "metadata": "5 hours ago | Test publisher",
                    "engine": "bing news",
                    "engines": ["bing news", "duckduckgo news", "untrusted"],
                },
                {
                    "title": "Dated news",
                    "url": "https://example.test/dated",
                    "publishedDate": "2026-04-01",
                    "metadata": "6 minutes ago | Other",
                },
            ]
        },
    )
    first, second = articles_from_result(result, 10)
    assert first.publish_time == "5 hours ago" and first.publisher == "Test publisher"
    assert first.engines == ["Bing News", "DuckDuckGo News"]
    assert not second.engines
    assert second.publish_time == "2026-04-01"


def test_topic_recovers_brave_pubdate_when_week_search_degrades():
    now = datetime(2026, 12, 14, 16, 7, tzinfo=ZoneInfo("America/New_York"))
    rows = [
        {"title": "Gold price rises", "url": "https://example.test/today", "pubdate": "7 hours ago"},
        {"title": "Earlier close", "url": "https://example.test/old", "pubdate": "19 hours ago"},
        {"title": "Undated report", "url": "https://example.test/unknown", "pubdate": ""},
        {"title": "Dated report", "url": "https://example.test/dated",
         "publishedDate": "2026-12-13T17:00:00Z", "pubdate": "1 hour ago"},
    ]
    result = CallToolResult(content=[], structuredContent={"results": [
        {"engine": "brave.news", "publishedDate": None, "metadata": "", **row} for row in rows
    ]})

    async def search(query, window):
        assert query == "Gold Price"
        if window == "week":
            raise SearchDegraded("No results with failed engines")
        return articles_from_result(result, 10)

    feed = asyncio.run(searxng_news(search, Topic("Gold Price"), now, now.date(), 5, CONFIG, "test"))
    article, undated = feed.articles
    assert article.link == "https://example.test/today"
    assert article.publish_time == "2026-12-14T09:07:00-05:00"
    assert article.engines == ["Brave News"]
    assert undated.link == "https://example.test/unknown"
    assert undated.publish_time is None
