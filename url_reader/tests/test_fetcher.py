import asyncio
import gzip

import httpx
import pytest

from main.fetcher.http_client import Downloader, MAX_BYTES
from main.fetcher.rate_limiter import Site
from main.services.url_reader import UrlReader

URL = "https://example.org/guide"


def page(content=b"Page text", media="text/plain", **headers):
    return httpx.Response(
        200, headers={"content-type": media, **headers}, stream=httpx.ByteStream(content)
    )


@pytest.fixture
def fixture(monkeypatch):
    monkeypatch.setenv("URL_READER_MODE", "allowlist")
    monkeypatch.setenv("URL_READER_ALLOWED_HOSTS", "example.org,docs.example.org")
    monkeypatch.setenv("URL_READER_PROXY", "http://proxy:3128")
    monkeypatch.setenv("HTTPS_PROXY", "http://unused:80")
    calls = []

    def configure(handler, robots=None):
        async def receive(request):
            assert request.method == "GET"
            assert not set(request.headers) & {"authorization", "cookie", "proxy-authorization", "referer"}
            calls.append(str(request.url))
            if request.url.path == "/robots.txt":
                return robots if robots is not None else httpx.Response(404)
            return await handler(request)

        def transport(**kwargs):
            assert kwargs["proxy"] == "http://proxy:3128" and not kwargs["trust_env"]
            return httpx.MockTransport(receive)

        monkeypatch.setattr(httpx, "AsyncHTTPTransport", transport)
        return Downloader()

    return configure, calls


def test_redirect_validated_rules_cached_no_cookies_or_fragment(fixture):
    configure, calls = fixture

    async def handler(request):
        if request.url.path == "/guide":
            return httpx.Response(302, headers={
                "Location": "https://docs.example.org/final", "set-cookie": "private=secret",
            })
        return page(gzip.compress(b"<p>Article</p>"), "text/html; charset=utf-8", **{"content-encoding": "gzip"})

    downloader = configure(handler)
    result = asyncio.run(downloader.fetch(URL + "?id=10#heading"))
    assert (result.data, result.media_type, result.charset, result.final_host) == (
        b"<p>Article</p>", "text/html", "utf-8", "docs.example.org",
    )
    assert calls == [
        "https://example.org/robots.txt", URL + "?id=10",
        "https://docs.example.org/robots.txt", "https://docs.example.org/final",
    ]


@pytest.mark.parametrize("target", ["https://other.example.org/", "/guide", "http://example.org/"])
def test_redirect_denied(fixture, target):
    configure, calls = fixture

    async def handler(request):
        return httpx.Response(301, headers={"Location": target})

    with pytest.raises(ValueError, match="redirect_denied"):
        asyncio.run(configure(handler).fetch(URL))
    assert calls == ["https://example.org/robots.txt", URL]


def test_robots_disallow_and_per_host_refusal(fixture):
    configure, calls = fixture

    async def handler(request):
        return httpx.Response(429, headers={"Retry-After": "60"})

    async def run():
        reader = configure(handler, page(b"User-agent: *\nDisallow: /private"))
        for path, reason in [("private", "access_blocked"), ("guide", "rate_limited"), ("other", "rate_limited")]:
            with pytest.raises(ValueError, match=reason):
                await reader.fetch("https://example.org/" + path)

    asyncio.run(run())
    assert calls == ["https://example.org/robots.txt", URL]


@pytest.mark.parametrize(("robots", "reason"), [
    (page(b"User-agent: *\nDisallow: /guide"), "robots_disallowed"),
    (page(b"private-policy", "text/html"), "robots_content_type"),
    (page(b"\xff"), "robots_invalid"),
    (httpx.Response(403), "robots_http_403"),
    (httpx.Response(302, headers={"Location": "/private"}), "robots_http_302"),
    (httpx.Response(404), "page_http_403"),
])
def test_access_logs_distinguish_policy_from_publisher_refusal(fixture, robots, reason, caplog):
    configure, calls = fixture

    async def forbidden(request):
        return httpx.Response(403, content="private-page")

    caplog.set_level("INFO", logger="url_reader")
    result = asyncio.run(UrlReader(configure(forbidden, robots)).read(URL))
    assert result.model_dump() == {"status": "error", "reason": "access_blocked"}
    assert f"outcome=access_blocked reason={reason} " in caplog.text
    assert "private" not in caplog.text and "example.org" not in caplog.text
    assert (URL in calls) == (reason == "page_http_403")


@pytest.mark.parametrize(("response", "reason"), [
    (page(b"GIF89a"), "unsupported_type"),
    (page(b"<p>File</p>", **{"content-disposition": "attachment"}), "unsupported_type"),
    (page(b"payload", "application/json"), "unsupported_type"),
    (page(b"payload", **{"content-encoding": "unknown"}), "unsupported_type"),
    (page(gzip.compress(b"A" * (MAX_BYTES + 1)), **{"content-encoding": "gzip"}), "too_large"),
    (page(b"", **{"content-length": str(MAX_BYTES + 1)}), "too_large"),
    (page(b"  "), "empty_content"),
    (httpx.Response(403), "access_blocked"),
    (httpx.Response(500), "unavailable"),
])
def test_unusable_bodies(fixture, response, reason, monkeypatch):
    configure, _ = fixture

    async def handler(request):
        return response

    async def no_wait(self):
        pass

    monkeypatch.setattr(Site, "pace", no_wait)
    with pytest.raises(ValueError, match=reason):
        asyncio.run(configure(handler).fetch(URL))


def test_no_direct_fallback_when_proxy_fails(fixture):
    configure, calls = fixture

    async def handler(request):
        raise httpx.ProxyError("sensitive network details")

    with pytest.raises(ValueError, match="^unavailable$"):
        asyncio.run(configure(handler).fetch(URL))
    assert calls == ["https://example.org/robots.txt", URL]


def test_concurrent_same_host_reads_share_rules_and_serialize(fixture):
    configure, calls = fixture
    active = 0

    async def handler(request):
        nonlocal active
        active += 1
        await asyncio.sleep(0)
        assert active == 1
        active -= 1
        return page()

    async def run():
        reader = configure(handler)
        await asyncio.gather(reader.fetch(URL), reader.fetch(URL + "2"))

    asyncio.run(run())
    assert calls == ["https://example.org/robots.txt", URL, URL + "2"]
