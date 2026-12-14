"""Authenticated SearXNG MCP access shared by news and chat."""

import asyncio
import json
import os
import re
from contextlib import AsyncExitStack
from time import monotonic
from urllib.parse import urlsplit

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from pydantic import BaseModel, Field

from main.llm.runtime.generation import log
from main.llm.schemas import ApiModel, NewsArticle
from main.utils.rate_limit import rate_limit_message

SEARCH_TOOL_NAME = "searxng_web_search"
MAX_RESULT_CHARS = 1200
NEWS_ENGINES = {
    "bing news": "Bing News",
    "duckduckgo news": "DuckDuckGo News",
    "google news": "Google News",
    "brave.news": "Brave News",
    "wikinews": "Wikinews",
    "startpage news": "Startpage News",
    "reuters": "Reuters",
}


class SearchUnavailable(RuntimeError):
    pass


class SearchDegraded(SearchUnavailable):
    """The MCP adapter reported no results and one or more failed engines."""


class WebQuery(ApiModel):
    query: str = Field(min_length=1, max_length=300, pattern=r"\S")


class WebResults(BaseModel):
    articles: list[NewsArticle]


def _parse_text(text: str) -> list:
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        blocks = re.findall(r"^Title: (.+?)\nDescription: (.*?)\nURL: (\S+)", text, re.M | re.S)
        if not blocks and not re.search(r"\bno (?:search )?results (?:were )?found\b", text, re.I):
            raise SearchUnavailable("Unrecognized search response")
        return [dict(title=t, content=c, url=u) for t, c, u in blocks]
    if isinstance(obj, dict):
        obj = obj.get("results")
    if not isinstance(obj, list):
        raise SearchUnavailable("Missing results")
    return obj


def articles_from_result(response, limit: int) -> list[NewsArticle]:
    if response.isError:
        # The adapter reports partial engine failures as a tool error on empty searches.
        # Do not forward the message, which includes the user's query.
        if any(block.type == "text" and rate_limit_message(block.text) for block in response.content):
            raise SearchUnavailable("MCP search rate limited")
        if any(
            block.type == "text"
            and re.match(r"^\s*(?:🔍\s*)?Search Degraded:\s*No results\b", block.text, re.I)
            for block in response.content
        ):
            raise SearchDegraded("No results with failed search engines")
        raise SearchUnavailable("MCP search returned an error")
    data = response.structuredContent
    if data and "results" in data:
        rows = data["results"]
    else:
        blocks = [b.text for b in response.content if b.type == "text"]
        if not blocks or sum(map(len, blocks)) > 1_000_000:
            raise SearchUnavailable("Invalid search response size")
        rows = [item for block in blocks for item in _parse_text(block)]
    if not isinstance(rows, list):
        raise SearchUnavailable("Invalid search results")
    articles = []
    for row in rows[:50]:
        if not isinstance(row, dict):
            continue
        link = str(row.get("url") or row.get("link") or "").strip()
        try:
            parsed = urlsplit(link)
        except ValueError:
            continue
        if parsed.scheme not in ("http", "https") or not parsed.hostname or len(link) > 2048:
            continue
        title = str(row.get("title") or "").strip()[:300]
        if not title:
            continue
        # When publishedDate is null, Brave News puts "7 hours ago" in
        # pubdate and Bing News uses "5 hours ago | Publisher" in metadata.
        pubdate = row.get("pubdate")
        metadata = row.get("metadata")
        age, _, source = metadata.partition(" | ") if isinstance(metadata, str) else ("", "", "")
        engines = row.get("engines")
        names = [row.get("engine"), *(engines if isinstance(engines, list) else [])]
        articles.append(
            NewsArticle(
                engines=list(dict.fromkeys(
                    NEWS_ENGINES[name] for name in names if isinstance(name, str) and name in NEWS_ENGINES
                )),
                title=title,
                link=link,
                summary=str(row.get("content") or row.get("description") or "")[:MAX_RESULT_CHARS],
                publisher=str(row.get("publisher") or source.strip() or parsed.hostname)[:150],
                publish_time=row.get("publishedDate")
                or row.get("published_date")
                or row.get("publish_time")
                or (pubdate.strip() if isinstance(pubdate, str) else None)
                or age.strip()
                or None,
            )
        )
        if len(articles) == limit:
            break
    if rows and not articles:
        raise SearchUnavailable("No usable article metadata")
    return articles


class SearxngMcpSearch:
    def __init__(self, url=None, auth_token=None):
        self.url = url or os.getenv("SEARXNG_MCP_URL", "http://searxng-mcp:3000/mcp")
        self.token = os.getenv("SEARXNG_MCP_AUTH_TOKEN") if auth_token is None else auth_token
        self._lock = asyncio.Lock()
        self._properties = None

    async def _arguments(self, session, query, news, limit, news_range):
        async with self._lock:
            if self._properties is None:
                tools = (await session.list_tools()).tools
                tool = next((t for t in tools if t.name == SEARCH_TOOL_NAME), None)
                if not tool or "query" not in tool.inputSchema.get("properties", {}):
                    raise SearchUnavailable("Search tool unavailable")
                self._properties = tool.inputSchema["properties"]
        args = {"query": query, "response_format": "json", "num_results": limit}
        if news:
            args["categories"] = "news"
            # Omit the field altogether for engines without time-range support.
            if news_range:
                args["time_range"] = news_range
        return {k: v for k, v in args.items() if k in self._properties}

    async def search(
        self, query: str, *, news=False, limit=10, news_range: str | None = "day"
    ) -> list[NewsArticle]:
        if not self.token:
            raise SearchUnavailable("SEARXNG_MCP_AUTH_TOKEN is not configured")
        started = monotonic()
        limit = min(20, max(1, limit))
        try:
            # Scope the transport and session to the same task. Never cache a stale session.
            async with (
                asyncio.timeout(25),
                httpx.AsyncClient(
                    headers={"Authorization": f"Bearer {self.token}"}, timeout=20
                ) as client,
                AsyncExitStack() as streams,
                streamable_http_client(self.url, http_client=client) as (read, write, _),
            ):
                # ClientSession closes both endpoints before the transport sends DELETE.
                # Keep the originals alive until the SDK stops its background SSE tasks
                # so a late notification cannot write into a closed receive channel.
                streams.enter_context(read)
                streams.enter_context(write)
                async with ClientSession(read.clone(), write.clone()) as session:
                    await session.initialize()
                    args = await self._arguments(session, query, news, limit, news_range)
                    response = await session.call_tool(SEARCH_TOOL_NAME, args)
            return articles_from_result(response, limit)
        except SearchDegraded:
            # A degraded search does not invalidate the discovered input schema.
            raise
        except Exception as exc:
            self._properties = None
            raise SearchUnavailable("MCP search unavailable") from exc
        finally:
            log.info("MCP search news=%s seconds=%.3f", news, monotonic() - started)
