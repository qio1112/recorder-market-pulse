"""Exercise real MCP framing and authentication without access to the internet."""

import asyncio
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import httpx
import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from main import server
from main.fetcher.http_client import Page
from main.schemas import PageText, Rejection
from main.services import url_reader

TOKEN = "reader-fixture"
LINK = "https://example.org/guide"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


@asynccontextmanager
async def connection(reader):
    app = server.create_app(reader, TOKEN)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), headers=HEADERS, base_url="http://localhost"
        ) as client,
    ):
        yield client


def test_authenticated_single_tool_and_sanitized_results(monkeypatch):
    monkeypatch.setattr(server, "check_worker", AsyncMock())
    page = PageText(text="Example", truncated=False, final_host="example.org", media_type="text/plain")
    reader = AsyncMock()
    reader.read.side_effect = [page, Rejection(reason="access_blocked")]

    async def run():
        async with connection(reader) as client:
            for header, status in [
                ({"Authorization": ""}, 401), ({"Authorization": "Bearer wrong"}, 401),
                ({"Host": "example.org"}, 421), ({"Origin": "https://example.org"}, 403),
            ]:
                assert (await client.post("/mcp", headers=header, json={})).status_code == status
            assert (await client.post("/mcp", content=b"a" * 17000)).status_code == 413

            async with (
                streamable_http_client("http://localhost/mcp", http_client=client) as (read, write, _),
                ClientSession(read, write) as session,
            ):
                await session.initialize()
                tool, = (await session.list_tools()).tools
                assert tool.name == "read_url" and tool.outputSchema
                assert tool.inputSchema["required"] == ["url"]
                assert tool.inputSchema["additionalProperties"] is False
                for args in ({"url": LINK, "cookie": "confidential"}, {"url": "x" * 2049}, {}):
                    error = await session.call_tool("read_url", args)
                    assert error.isError
                    assert error.structuredContent == {"status": "error", "reason": "invalid_url"}
                    assert "confidential" not in error.model_dump_json()
                success = await session.call_tool("read_url", {"url": LINK})
                assert success.structuredContent == page.model_dump(exclude_none=True)
                blocked = await session.call_tool("read_url", {"url": LINK})
                assert blocked.isError and blocked.structuredContent["reason"] == "access_blocked"
                assert LINK not in blocked.model_dump_json()

    asyncio.run(run())
    assert reader.read.await_count == 2


def test_reader_does_not_echo_sensitive_exceptions_or_log_content(monkeypatch, caplog):
    body = Page(b"private-page", "text/plain", None, "example.org")
    downloader = AsyncMock()
    downloader.fetch.side_effect = [ValueError("secret"), RuntimeError("secret"), body, body]
    monkeypatch.setattr(url_reader, "extract", AsyncMock(side_effect=[
        {"text": "x" * 1201, "truncated": True}, {"text": "private-page", "truncated": False}
    ]))
    service = url_reader.UrlReader(downloader)
    caplog.set_level("INFO")
    for _ in range(3):
        assert asyncio.run(service.read(LINK)) == Rejection(reason="unavailable")
    assert asyncio.run(service.read(LINK)).text == "private-page"
    assert all(word not in caplog.text for word in ["private-page", "secret", LINK])


def test_deadline_queue_and_cancellation_release_capacity():
    async def run():
        entered = asyncio.Event()
        forever = asyncio.Event()

        async def stalled(url):
            entered.set()
            await forever.wait()

        downloader = AsyncMock()
        downloader.fetch.side_effect = stalled
        reader = url_reader.UrlReader(downloader, concurrency=1, waiting=1)
        first = asyncio.create_task(reader.read(LINK))
        await entered.wait()
        second = asyncio.create_task(reader.read(LINK))
        await asyncio.sleep(0)
        assert await reader.read(LINK) == Rejection(reason="busy")
        first.cancel()
        second.cancel()
        await asyncio.gather(first, second, return_exceptions=True)
        reader.timeout = 0.01
        assert await reader.read(LINK) == Rejection(reason="timeout")
        downloader.fetch.side_effect = ValueError("unsupported_type")
        assert await reader.read(LINK) == Rejection(reason="unsupported_type")

    asyncio.run(run())


def test_client_disconnect_stops_unfinished_download():
    async def run():
        started = asyncio.Event()
        stopped = asyncio.Event()

        async def stalled(url):
            try:
                started.set()
                await asyncio.Event().wait()
            finally:
                stopped.set()

        async def disconnect():
            await started.wait()
            return {"type": "http.disconnect"}

        reader = AsyncMock()
        reader.read.side_effect = stalled
        request = AsyncMock()
        request.receive.side_effect = disconnect
        result = await server._read_until_disconnect(reader, LINK, request)
        assert isinstance(result, Rejection) and stopped.is_set()

    asyncio.run(run())
