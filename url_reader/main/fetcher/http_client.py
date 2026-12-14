"""Fetch a single public page through the mandatory CONNECT proxy."""

import os
import zlib
from contextlib import asynccontextmanager
from dataclasses import dataclass
from time import monotonic

import httpx

from main.access import AccessBlocked
from main.security.destination_policy import DestinationPolicy
from main.security.url_validator import validate_url
from .rate_limiter import USER_AGENT, Site, Sites

MAX_BYTES = 2 * 1024 * 1024
MAX_REDIRECTS = 3


@dataclass(frozen=True)
class Page:
    data: bytes
    media_type: str
    charset: str | None
    final_host: str


async def _body(response: httpx.Response, limit: int) -> bytes:
    length = response.headers.get("content-length", "")
    if length.isdecimal() and (len(length) > 10 or int(length) > limit):
        raise ValueError("too_large")
    encoding = response.headers.get("content-encoding", "identity").lower()
    if encoding not in ("identity", "gzip"):
        raise ValueError("unsupported_type")

    # Cap output *while* inflating. A limit checked after HTTPX decodes the body
    # could already have allowed one compressed chunk to exhaust memory.
    decoder = zlib.decompressobj(16 + zlib.MAX_WBITS) if encoding == "gzip" else None
    data = bytearray()
    transferred = 0
    async for chunk in response.aiter_raw():
        transferred += len(chunk)
        if transferred > limit:
            raise ValueError("too_large")
        data.extend(decoder.decompress(chunk, limit + 1 - len(data)) if decoder else chunk)
        if len(data) > limit:
            raise ValueError("too_large")
    if decoder and (not decoder.eof or decoder.unused_data):
        raise ValueError("unsupported_type")
    return bytes(data)


@asynccontextmanager
async def _get(transport: httpx.AsyncBaseTransport, url: httpx.URL, site: Site):
    await site.pace()
    # Use the transport directly so cookies and automatic redirects never enter
    # the request path. Only fixed public headers are sent on every hop.
    request = httpx.Request(
        "GET", url,
        headers={"User-Agent": USER_AGENT, "Accept": "text/html, text/plain", "Accept-Encoding": "gzip"},
        extensions={"timeout": httpx.Timeout(5).as_dict()},
    )
    response = await transport.handle_async_request(request)
    try:
        if response.status_code == 429 or (
            response.status_code == 503 and "retry-after" in response.headers
        ):
            site.backoff(response.headers.get("retry-after", ""))
            raise ValueError("rate_limited")
        yield response
    finally:
        await response.aclose()


async def _check_site(transport: httpx.AsyncBaseTransport, url: httpx.URL, site: Site):
    if site.expires <= monotonic():
        robots = url.copy_with(path="/robots.txt", query=None)
        async with _get(transport, robots, site) as response:
            if response.status_code in {404, 410}:
                site.set_rules(b"")
            elif response.status_code != 200:
                # Never treat an unavailable policy or redirect as permission.
                raise AccessBlocked(f"robots_http_{response.status_code}")
            elif _media_type(response) != "text/plain":
                raise AccessBlocked("robots_content_type")
            else:
                site.set_rules(await _body(response, 128 * 1024))
    if not site.rules.can_fetch(USER_AGENT, str(url)):
        raise AccessBlocked("robots_disallowed")


def _media_type(response: httpx.Response) -> str:
    return response.headers.get("content-type", "").partition(";")[0].strip().lower()


class Downloader:
    def __init__(self):
        self.policy = DestinationPolicy.from_env()
        self.proxy = os.getenv("URL_READER_PROXY", "http://egress-proxy:3128")
        self.sites = Sites()

    async def fetch(self, url: str) -> Page:
        target = validate_url(url, self.policy)
        try:
            # A separate connection per hop makes the proxy apply the address
            # policy again even when a redirect stays on the original host.
            async with httpx.AsyncHTTPTransport(
                proxy=self.proxy, trust_env=False,
                limits=httpx.Limits(max_keepalive_connections=0),
            ) as transport:
                return await self._fetch(transport, target)
        except httpx.TimeoutException:
            raise ValueError("timeout") from None
        except httpx.ProxyError as exc:
            reason = "destination_denied" if str(exc).startswith("403 ") else "unavailable"
            raise ValueError(reason) from None
        except (httpx.HTTPError, httpx.InvalidURL, OSError):
            raise ValueError("unavailable") from None
        except zlib.error:
            raise ValueError("unsupported_type") from None

    async def _fetch(self, transport: httpx.AsyncBaseTransport, url: httpx.URL) -> Page:
        visited: set[httpx.URL] = set()
        while True:
            if len(visited) > MAX_REDIRECTS or url in visited:
                raise ValueError("redirect_denied")
            visited.add(url)
            host = url.raw_host.decode("ascii")
            site = self.sites.get(host)
            async with site.lock:
                await _check_site(transport, url, site)
                async with _get(transport, url, site) as response:
                    if response.status_code in {301, 302, 303, 307, 308}:
                        try:
                            url = validate_url(response.headers.get("location", ""), self.policy, base=url)
                        except ValueError:
                            raise ValueError("redirect_denied") from None
                        continue
                    if response.status_code in {401, 403, 407, 451}:
                        raise AccessBlocked(f"page_http_{response.status_code}")
                    if response.status_code != 200:
                        raise ValueError("unavailable")
                    media_type = _media_type(response)
                    if media_type not in {"text/plain", "text/html"} or "attachment" in response.headers.get(
                        "content-disposition", ""
                    ).lower():
                        raise ValueError("unsupported_type")
                    data = await _body(response, MAX_BYTES)
                    if not data.strip():
                        raise ValueError("empty_content")
                    if b"\x00" in data or data.startswith((b"%PDF-", b"PK\x03\x04", b"GIF8", b"\x89PNG", b"\xff\xd8\xff")):
                        raise ValueError("unsupported_type")
                    return Page(data, media_type, response.charset_encoding, host)
