"""Typed client for the optional, stateless URL reader MCP service."""

import asyncio
import os
from datetime import date, datetime
from pathlib import Path
from typing import Literal

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .web_search import MAX_RESULT_CHARS


class ReadPage(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    status: Literal["ok"]
    text: str = Field(min_length=1, max_length=MAX_RESULT_CHARS, pattern=r"\S")
    media_type: Literal["text/html", "text/plain"]
    final_host: str = Field(min_length=1, max_length=253)
    truncated: bool
    title: str | None = Field(default=None, max_length=300)
    published_at: str | None = Field(default=None, max_length=40)

    @field_validator("published_at")
    @classmethod
    def check_date(cls, value):
        if value is not None:
            if len(value) == 10:
                date.fromisoformat(value)
            elif datetime.fromisoformat(value).tzinfo is None:
                raise ValueError("Expected an offset-aware timestamp")
        return value


def _read_token(path: Path) -> str:
    # The reader may write to the socket volume. Never follow a token symlink
    # into Market Pulse's private files, or block on an unexpected FIFO.
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as source:
        data = source.read(1025)
    token = data.decode("ascii").strip()
    if not token or len(data) > 1024 or not token.isprintable():
        raise ValueError("Invalid reader credential")
    return token


async def _check_response(response: httpx.Response) -> None:
    # The local server uses fixed-length JSON replies. Bound the body before
    # the SDK buffers it, including the compatibility copy in content[].
    if (
        response.headers.get("content-encoding", "identity") != "identity"
        or not 0 <= int(response.headers.get("content-length", "-1")) <= 64 * 1024
        or "transfer-encoding" in response.headers
    ):
        raise ValueError("Unexpected reader response framing")


class UrlReaderMcpClient:
    def __init__(self):
        self.socket = os.getenv("URL_READER_SOCKET", "/run/reader/mcp.sock")
        self.token_file = Path(os.getenv("URL_READER_TOKEN_FILE", "/run/reader/token"))

    async def read(self, url: str) -> ReadPage | None:
        # Both the token and the socket are local to the reader. Do not borrow
        # SearXNG credentials or allow a proxy to see this request.
        token = await asyncio.to_thread(_read_token, self.token_file)
        async with (
            asyncio.timeout(16),
            httpx.AsyncClient(
                transport=httpx.AsyncHTTPTransport(uds=self.socket),
                headers={"Authorization": f"Bearer {token}", "Accept-Encoding": "identity"},
                event_hooks={"response": [_check_response]},
                trust_env=False,
                timeout=16,
            ) as client,
            streamable_http_client("http://localhost/mcp", http_client=client) as (read, write, _),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            result = await session.call_tool("read_url", {"url": url})

        if result.isError:
            return None
        return ReadPage.model_validate(result.structuredContent)
