import asyncio
from types import SimpleNamespace

import httpx
import pytest
from mcp.server.fastmcp import FastMCP

from main.llm.tools.web_search import (
    SearchUnavailable,
    SearxngMcpSearch,
    articles_from_result,
)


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
            first, second = await asyncio.gather(
                search.search("Apple", news=True), search.search("Other")
            )
            assert first == second
            assert first[0].publisher == "source.test"
            assert search._properties["query"]["type"] == "string"

    asyncio.run(run())
    assert headers == [{"Authorization": "Bearer sample"}] * 2
    assert sorted(calls) == [("Apple", "news", "day", "json", 10), ("Other", "", "", "json", 10)]


def test_mcp_search_requires_auth_token():
    with pytest.raises(SearchUnavailable, match="TOKEN"):
        asyncio.run(SearxngMcpSearch(auth_token="").search("sample"))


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


def test_mcp_discovery_restarts_after_timeout(monkeypatch):
    from contextlib import asynccontextmanager

    from main.llm.tools import web_search

    calls = []

    @asynccontextmanager
    async def transport(*args, **kwargs):
        if not calls:
            calls.append("timeout")
            raise TimeoutError
        yield object(), object(), None

    class Session:
        def __init__(self, *args):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            pass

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
    assert second.publish_time == "2026-04-01"
