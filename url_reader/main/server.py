"""Stateless MCP on a private Unix socket. No TCP listener or public endpoint."""

import asyncio
from contextlib import asynccontextmanager
import logging
import os
from pathlib import Path
import secrets

import uvicorn
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.datastructures import Headers
from starlette.responses import Response
from starlette.routing import Route

from main.extractor.worker import check_worker
from main.fetcher.http_client import Downloader
from main.schemas import OUTPUT_SCHEMA, ReadRequest, Rejection
from main.services.url_reader import UrlReader

SOCKET = Path("/run/reader/mcp.sock")


async def _read_until_disconnect(reader, url, request):
    # Stateless MCP cannot send cancellation over a second session. The SDK has
    # consumed this POST's body, so the next ASGI receive waits for disconnect.
    download = asyncio.create_task(reader.read(url))
    disconnected = asyncio.create_task(request.receive())
    try:
        await asyncio.wait((download, disconnected), return_when=asyncio.FIRST_COMPLETED)
        if not download.done():
            return Rejection(reason="unavailable")
        return download.result()
    finally:
        for task in (download, disconnected):
            task.cancel()
        await asyncio.gather(download, disconnected, return_exceptions=True)


def create_app(reader: UrlReader, token: str) -> Starlette:
    server = Server("url-reader")
    manager = StreamableHTTPSessionManager(
        server, stateless=True, json_response=True,
        security_settings=TransportSecuritySettings(allowed_hosts=["localhost"]),
    )

    @server.list_tools()
    async def tools():
        return [types.Tool(
            name="read_url", description="Extract untrusted plain text from one public HTTPS page.",
            inputSchema=ReadRequest.model_json_schema(), outputSchema=OUTPUT_SCHEMA,
        )]

    # Validate here because the SDK's default validation error can echo the caller's URL.
    @server.call_tool(validate_input=False)
    async def call(name, arguments):
        try:
            request = ReadRequest.model_validate(arguments)
        except ValidationError:
            result = Rejection(reason="invalid_url")
        else:
            if name == "read_url":
                result = await _read_until_disconnect(reader, request.url, server.request_context.request)
            else:
                result = Rejection(reason="invalid_url")
        return types.CallToolResult(
            isError=isinstance(result, Rejection),
            structuredContent=result.model_dump(exclude_none=True),
            content=[types.TextContent(type="text", text=result.model_dump_json(exclude_none=True))],
        )

    class Endpoint:
        async def __call__(self, scope, receive, send):
            headers = Headers(scope=scope)
            if not secrets.compare_digest(headers.get("authorization", "").encode(), b"Bearer " + token.encode()):
                return await Response(status_code=401)(scope, receive, send)
            # The client sends fixed-size JSON requests. Bound them before the SDK buffers any body.
            length = headers.get("content-length", "")
            if not length.isdecimal() or len(length) > 5 or int(length) > 16384 or "transfer-encoding" in headers:
                return await Response(status_code=413)(scope, receive, send)
            await manager.handle_request(scope, receive, send)

    @asynccontextmanager
    async def lifespan(app):
        await check_worker()
        async with manager.run():
            yield

    return Starlette(routes=[Route("/mcp", Endpoint(), methods=["POST"])], lifespan=lifespan)


def main():
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s %(message)s")
    logging.getLogger("url_reader").setLevel(logging.INFO)
    # The only shared mount holds the socket and its ephemeral credential. Market
    # Pulse mounts it read-only and rereads the token across reader restarts.
    os.umask(0o077)
    token = secrets.token_hex(32)
    temporary = SOCKET.with_name("token.new")
    temporary.write_text(token, encoding="ascii")
    temporary.replace(SOCKET.with_name("token"))
    SOCKET.unlink(missing_ok=True)
    app = create_app(UrlReader(Downloader()), token)
    uvicorn.run(app, uds=str(SOCKET), access_log=False, log_level="warning", ws="none")


if __name__ == "__main__":
    main()
