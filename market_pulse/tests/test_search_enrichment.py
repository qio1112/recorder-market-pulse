import asyncio
from time import monotonic
from unittest.mock import AsyncMock

import httpx
import pytest
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolResult
from pydantic import ValidationError

from main.llm.registry import build_registry
from main.llm.schemas import NewsArticle
from main.llm.tools.search_enrichment import ReadBatch, SearchEnrichmentService
from main.llm.tools.url_reader import ReadPage, UrlReaderMcpClient
from main.llm.tools.web_search import articles_from_result


def hit(i=0):
    return NewsArticle(
        title="Microsoft announces new office",
        link=f"https://site.test/{i}",
        summary="Microsoft announces...",
        engines=["Bing News"],
    )


def page(i=0, **changes):
    data = dict(
        status="ok", final_host="site.test", media_type="text/html", truncated=False,
        text=f"Microsoft announces a new office with facilities for {i} staff.",
    )
    return ReadPage(**{**data, **changes})


@pytest.mark.parametrize("size", [800, 801, 1199, 1200, 1201])
@pytest.mark.parametrize("field", ["content", "description"])
def test_original_result_limit_counts_unicode_characters(size, field):
    row = {"title": "Sample", "url": hit().link, field: "書" * size}
    response = CallToolResult(content=[], structuredContent={"results": [row]})
    assert articles_from_result(response, 1)[0].summary == "書" * min(1200, size)
    assert row[field] == "書" * size


def test_stateless_reader_mcp_validates_structured_result_and_dedicated_credentials(tmp_path, monkeypatch):
    server = FastMCP(
        "test reader", stateless_http=True, json_response=True,
        transport_security=TransportSecuritySettings(allowed_hosts=["localhost"]),
    )
    calls = []

    @server.tool()
    def read_url(url: str) -> CallToolResult:
        calls.append(url)
        if url == hit(1).link:
            return CallToolResult(content=[], isError=True, structuredContent={"status": "error"})
        data = page().model_dump()
        if url == hit(2).link:
            data["text"] = "x" * 1201
        return CallToolResult(content=[], structuredContent=data)

    token_file = tmp_path / "token"
    token_file.write_text("reader-only\n")
    monkeypatch.setenv("URL_READER_TOKEN_FILE", str(token_file))
    monkeypatch.setenv("SEARXNG_MCP_AUTH_TOKEN", "secret-for-another-service")
    monkeypatch.setenv("URL_READER_SOCKET", "/socket/reader.sock")
    app = server.streamable_http_app()
    requests = []

    async def check_auth(scope, receive, send):
        headers = dict(scope["headers"])
        requests.append((scope["path"], headers[b"authorization"]))
        await app(scope, receive, send)

    def transport(*, uds):
        assert uds == "/socket/reader.sock"
        return httpx.ASGITransport(app=check_auth)

    monkeypatch.setattr(httpx, "AsyncHTTPTransport", transport)

    async def run():
        async with server.session_manager.run():
            reader = UrlReaderMcpClient()
            assert await reader.read(hit().link) == page()
            assert await reader.read(hit(1).link) is None
            with pytest.raises(ValidationError):
                await reader.read(hit(2).link)

    asyncio.run(run())
    assert calls == [hit(i).link for i in range(3)]
    assert requests and set(requests) == {("/mcp", b"Bearer reader-only")}


def test_enrichment_is_opt_in_and_missing_credentials_do_not_break_startup(runtime, monkeypatch, tmp_path):
    monkeypatch.setenv("SEARXNG_ENRICHMENT_ENABLED", "false")
    registry = build_registry(runtime=runtime)
    assert registry.services["chat"].enrichment is None
    assert registry.services["stock_news"].enrichment is None
    monkeypatch.setenv("SEARXNG_ENRICHMENT_ENABLED", "true")
    monkeypatch.setenv("URL_READER_TOKEN_FILE", str(tmp_path / "absent"))
    registry = build_registry(runtime=runtime)
    service = registry.services["chat"].enrichment
    assert service is registry.services["stock_news"].enrichment
    batch = ReadBatch(deadline=monotonic() + 1)
    assert asyncio.run(service.enrich([hit()], batch, seconds=1)) == [hit()]


def test_partial_timeout_preserves_hits_in_order_and_releases_capacity(caplog):
    caplog.set_level("INFO", logger="uvicorn.error")
    cancelled = []
    active = peak = 0

    async def read(url):
        nonlocal active, peak
        i = int(url.rsplit("/", 1)[1])
        active += 1
        peak = max(peak, active)
        try:
            await asyncio.sleep(0.01 if i == 0 else 0)
            if i == 6:
                return None
            if i == 7:
                raise ValueError("sensitive-url")
            if i >= 8:
                try:
                    await asyncio.sleep(5)
                except asyncio.CancelledError:
                    cancelled.append(i)
                    raise
            return page(i)
        finally:
            active -= 1

    service = SearchEnrichmentService(AsyncMock(read=read))
    hits = [hit(i) for i in range(10)]
    output = asyncio.run(service.enrich(hits, ReadBatch(deadline=monotonic() + 1), seconds=0.1))
    assert [a.link for a in output] == [a.link for a in hits]
    assert [a.summary for a in output[:6]] == [page(i).text for i in range(6)]
    assert output[6:] == hits[6:] and sorted(cancelled) == [8, 9]
    assert all(a.engines == ["Bing News"] for a in output)
    assert all(a.summary == hit().summary for a in hits)
    assert peak == 4 and active == 0
    assert "'no_page': 2" in caplog.text and "'deadline': 2" in caplog.text
    assert "sensitive-url" not in caplog.text and "site.test" not in caplog.text


def test_request_local_reads_are_coalesced_and_reused():
    reader = AsyncMock()
    reader.read.return_value = page()
    service = SearchEnrichmentService(reader)

    async def run():
        batch = ReadBatch(deadline=monotonic() + 1)
        one, two = await asyncio.gather(
            service.enrich([hit(), hit()], batch, seconds=1),
            service.enrich([hit()], batch, seconds=1),
        )
        assert one == two * 2 and one[0].summary == page().text
        assert await service.enrich([hit()], batch, seconds=1) == two
        assert reader.read.await_count == 1
        await service.enrich([hit()], ReadBatch(deadline=batch.deadline), seconds=1)
        assert reader.read.await_count == 2

    asyncio.run(run())


@pytest.mark.parametrize(("result", "reason"), [
    (None, "no_page"),
    (page(text="Short"), "not_longer"),
    (page(text="Unrelated content from an unrelated site"), "title_mismatch"),
    (page(text="Microsoft announces updates. Accept all cookies to continue."), "boilerplate"),
    (page(final_host="other.test"), "host_mismatch"),
])
def test_unusable_reads_preserve_snippets(result, reason, caplog):
    caplog.set_level("INFO", logger="uvicorn.error")
    reader = AsyncMock()
    reader.read.return_value = result
    service = SearchEnrichmentService(reader)
    hits = [hit(), hit().model_copy(update={"link": "http://site.test/insecure"})]
    batch = ReadBatch(deadline=monotonic() + 1)
    assert asyncio.run(service.enrich(hits, batch, seconds=1)) == hits
    reader.read.assert_awaited_once_with(hit().link)
    assert f"'{reason}': 1" in caplog.text and "'ineligible': 1" in caplog.text
    assert "site.test" not in caplog.text and "Microsoft" not in caplog.text


def test_expired_budget_skips_reads_and_cancellation_propagates():
    started = asyncio.Event()

    async def read(url):
        started.set()
        await asyncio.sleep(5)

    async def run():
        service = SearchEnrichmentService(AsyncMock(read=read))
        assert await service.enrich([hit()], ReadBatch(deadline=0), seconds=1) == [hit()]
        assert not started.is_set()
        batch = ReadBatch(deadline=monotonic() + 1)
        task = asyncio.create_task(service.enrich([hit()], batch, seconds=1))
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert batch.tasks[hit().link].cancelled()

    asyncio.run(run())


def test_one_malformed_or_unrelated_result_does_not_change_good_neighbors():
    reader = AsyncMock()
    reader.read.return_value = page()
    hits = [
        hit(1),
        hit(2).model_copy(update={"link": "https://[invalid"}),
        hit(3).model_copy(update={"link": "https://user:secret@site.test/path"}),
        hit(4).model_copy(update={"title": "The latest news from today"}),
        hit(5),
    ]
    service = SearchEnrichmentService(reader)
    batch = ReadBatch(deadline=monotonic() + 1)
    output = asyncio.run(service.enrich(hits, batch, seconds=1))
    assert output[0].summary == output[4].summary == page().text
    assert output[1:4] == hits[1:4]
    assert {call.args[0] for call in reader.read.await_args_list} == {
        hit(1).link, hit(4).link, hit(5).link,
    }


def test_reader_rejects_malformed_timestamps_and_unexpected_fields():
    with pytest.raises(ValidationError):
        page(published_at="not-a-date")
    with pytest.raises(ValidationError):
        page(published_at="2026-01-01T12:00:00")
    with pytest.raises(ValidationError):
        page(html="<body>markup</body>")


def test_evidence_validator_exception_is_local_to_the_hit():
    reader = AsyncMock()
    reader.read.side_effect = [page(1), page(2)]

    def accept(result):
        if result == page(1):
            raise ValueError("bad metadata")
        return True

    service = SearchEnrichmentService(reader)
    batch = ReadBatch(deadline=monotonic() + 1)
    output = asyncio.run(service.enrich([hit(1), hit(2)], batch, seconds=1, accept=accept))
    assert output[0] == hit(1) and output[1].summary == page(2).text


def test_reader_does_not_follow_secret_symlinks(tmp_path, monkeypatch):
    token = tmp_path / "token"
    secret = tmp_path / "secret"
    secret.write_text("unrelated")
    token.symlink_to(secret)
    monkeypatch.setenv("URL_READER_TOKEN_FILE", str(token))
    with pytest.raises(OSError):
        asyncio.run(UrlReaderMcpClient().read(hit().link))


@pytest.mark.parametrize("snippet", [
    "The office will employ 420 staff, up 25%.",
    "Employees relocate after the downtown campus closes.",
])
def test_longer_page_must_preserve_useful_snippet_evidence(snippet):
    article = hit().model_copy(update={"summary": snippet})
    reader = AsyncMock()
    reader.read.return_value = page(text="Microsoft announces an office. Here is a history of its early years.")
    service = SearchEnrichmentService(reader)
    result = asyncio.run(service.enrich([article], ReadBatch(deadline=monotonic() + 1), seconds=1))
    assert result == [article]


def test_exact_page_title_can_confirm_a_heading_omitted_from_body():
    article = hit().model_copy(update={"title": "Example Domain", "summary": "Short"})
    reader = AsyncMock()
    reader.read.side_effect = [
        page(title="Example Domain", text="This domain is for use in documentation examples."),
        page(title="Example Domain", text="A long and completely unrelated response."),
    ]
    service = SearchEnrichmentService(reader)
    hits = [article, article.model_copy(update={"link": hit(2).link})]
    first, second = asyncio.run(service.enrich(hits, ReadBatch(deadline=monotonic() + 1), seconds=1))
    assert "documentation" in first.summary and second.summary == "Short"
