"""Authenticated SearXNG MCP access shared by news and chat."""

import asyncio
import json
import os
import re
from time import monotonic
from urllib.parse import urlsplit

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from pydantic import BaseModel, Field

from main.llm.runtime.generation import log
from main.llm.schemas import ApiModel, NewsArticle

SEARCH_TOOL_NAME = "searxng_web_search"


class SearchUnavailable(RuntimeError):
    pass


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
        parsed = urlsplit(link)
        if parsed.scheme not in ("http", "https") or not parsed.hostname or len(link) > 2048:
            continue
        title = str(row.get("title") or "").strip()[:300]
        if not title:
            continue
        # Bing News through SearXNG often exposes "5 hours ago | Publisher"
        # in metadata while leaving publishedDate null.
        metadata = row.get("metadata")
        age, _, source = metadata.partition(" | ") if isinstance(metadata, str) else ("", "", "")
        articles.append(
            NewsArticle(
                title=title,
                link=link,
                summary=str(row.get("content") or row.get("description") or "")[:800],
                publisher=str(row.get("publisher") or source.strip() or parsed.hostname)[:150],
                publish_time=row.get("publishedDate")
                or row.get("published_date")
                or row.get("publish_time")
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
            args.update(categories="news", time_range=news_range)
        return {k: v for k, v in args.items() if k in self._properties}

    async def search(self, query: str, *, news=False, limit=10, news_range="day") -> list[NewsArticle]:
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
                streamable_http_client(self.url, http_client=client) as (read, write, _),
            ):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    args = await self._arguments(session, query, news, limit, news_range)
                    response = await session.call_tool(SEARCH_TOOL_NAME, args)
            return articles_from_result(response, limit)
        except Exception as exc:
            self._properties = None
            raise SearchUnavailable("MCP search unavailable") from exc
        finally:
            log.info("MCP search news=%s seconds=%.3f", news, monotonic() - started)
